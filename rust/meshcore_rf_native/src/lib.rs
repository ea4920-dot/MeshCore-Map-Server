//! Pure LOS/Fresnel numerical kernel. DEM reads, budget charging, ranking and
//! validation stay in the existing Python implementation.
use pyo3::prelude::*;
use std::time::{Duration, Instant};
use rayon::prelude::*;
use std::sync::OnceLock;

const LIGHT_SPEED_M_S: f64 = 299_792_458.0;

#[pyfunction]
#[pyo3(signature = (fractions, elevations, distance_m, first_height, second_height, frequency_mhz, calculate_fresnel, curvature_radius, remaining_seconds=None))]
fn evaluate_profile(
    py: Python<'_>,
    fractions: Vec<f64>,
    elevations: Vec<f64>,
    distance_m: f64,
    first_height: f64,
    second_height: f64,
    frequency_mhz: f64,
    calculate_fresnel: bool,
    curvature_radius: f64,
    remaining_seconds: Option<f64>,
) -> PyResult<(String, Option<f64>, Option<f64>)> {
    if fractions.len() != elevations.len() || fractions.len() < 2 {
        return Err(pyo3::exceptions::PyValueError::new_err("fractions/elevations length mismatch"));
    }
    if !distance_m.is_finite() || !frequency_mhz.is_finite() || frequency_mhz <= 0.0
        || !curvature_radius.is_finite() || curvature_radius <= 0.0
        || !first_height.is_finite() || !second_height.is_finite()
        || fractions.iter().any(|x| !x.is_finite())
        || elevations.iter().any(|x| !x.is_finite())
    {
        return Err(pyo3::exceptions::PyValueError::new_err("non-finite RF kernel input"));
    }
    let limit = remaining_seconds.map(|s| Duration::from_secs_f64(s.max(0.0)));
    // Releasing the GIL enables native concurrency in the Stage 3 scheduler.
    let result = py.allow_threads(move || {
        let started = Instant::now();
        let mut min_clearance: Option<f64> = None;
        let mut min_ratio: Option<f64> = None;
        let first_elevation = elevations[0];
        let second_elevation = elevations[elevations.len() - 1];
        for index in 1..(fractions.len() - 1) {
            if let Some(duration) = limit {
                if started.elapsed() >= duration {
                    return ("deadline".to_string(), None, None);
                }
            }
            let fraction = fractions[index];
            let terrain = elevations[index];
            // Keep the reference Python expression's operation order.
            let line_height = first_elevation + first_height
                + (second_elevation + second_height - first_elevation - first_height) * fraction;
            let curvature_drop = distance_m * fraction * distance_m * (1.0 - fraction)
                / (2.0 * curvature_radius);
            if terrain > line_height - curvature_drop {
                return ("blocked".to_string(), None, None);
            }
            let clearance_m = line_height - curvature_drop - terrain;
            if !calculate_fresnel || distance_m <= 0.0 {
                continue;
            }
            let wavelength_m = LIGHT_SPEED_M_S / (frequency_mhz * 1_000_000.0);
            let d1 = distance_m * fraction;
            let d2 = distance_m * (1.0 - fraction);
            let radius_m = (wavelength_m * d1 * d2 / (d1 + d2)).sqrt();
            if radius_m > 0.0 {
                let ratio = clearance_m / radius_m;
                if min_clearance.is_none_or(|current| clearance_m < current) {
                    min_clearance = Some(clearance_m);
                }
                if min_ratio.is_none_or(|current| ratio < current) {
                    min_ratio = Some(ratio);
                }
            }
        }
        ("clear".to_string(), min_clearance, min_ratio)
    });
    Ok(result)
}

// Experimental Stage 3A: two-worker numerical batch. No DEM handles or shared
// planner budgets enter this API; callers must pre-sample independently.
// Each item: (fractions, elevations, distance, first_height, second_height,
// frequency_mhz, calculate_fresnel, curvature_radius).
type ProfileInput = (Vec<f64>, Vec<f64>, f64, f64, f64, f64, bool, f64);
type ProfileResult = (String, Option<f64>, Option<f64>);
static WORKERS: OnceLock<rayon::ThreadPool> = OnceLock::new();

#[pyfunction]
fn evaluate_profiles_batch(py: Python<'_>, profiles: Vec<ProfileInput>) -> PyResult<Vec<ProfileResult>> {
    // Reject bad inputs before spawning work. Bound batch allocation.
    if profiles.len() > 4096 {
        return Err(pyo3::exceptions::PyValueError::new_err("batch exceeds 4096 profiles"));
    }
    for (fractions, elevations, distance, h1, h2, frequency, fresnel, radius) in &profiles {
        let _ = fresnel;
        if fractions.len() != elevations.len() || fractions.len() < 2 || fractions.len() > 100_000
            || !distance.is_finite() || !h1.is_finite() || !h2.is_finite()
            || !frequency.is_finite() || *frequency <= 0.0 || !radius.is_finite() || *radius <= 0.0
            || fractions.iter().any(|v| !v.is_finite()) || elevations.iter().any(|v| !v.is_finite()) {
            return Err(pyo3::exceptions::PyValueError::new_err("invalid batch profile"));
        }
    }
    let pool = WORKERS.get_or_init(|| rayon::ThreadPoolBuilder::new().num_threads(2).build()
        .expect("two-worker Rayon pool creation failed"));
    let results = py.allow_threads(|| pool.install(|| profiles.par_iter().map(|p| {
        let (fractions, elevations, distance, h1, h2, frequency, fresnel, radius) = p;
        let mut min_clearance: Option<f64> = None;
        let mut min_ratio: Option<f64> = None;
        let first = elevations[0];
        let second = elevations[elevations.len()-1];
        for i in 1..fractions.len()-1 {
            let f = fractions[i];
            let line = first + h1 + (second + h2 - first - h1) * f;
            let drop = distance * f * distance * (1.0-f) / (2.0*radius);
            let terrain = elevations[i];
            if terrain > line - drop { return ("blocked".to_string(), None, None); }
            let clearance = line - drop - terrain;
            if *fresnel && *distance > 0.0 {
                let wavelength = LIGHT_SPEED_M_S / (frequency * 1_000_000.0);
                let d1 = distance * f;
                let d2 = distance * (1.0-f);
                let r = (wavelength * d1 * d2 / (d1+d2)).sqrt();
                if r > 0.0 {
                    let ratio = clearance / r;
                    if min_clearance.is_none_or(|v| clearance < v) { min_clearance = Some(clearance); }
                    if min_ratio.is_none_or(|v| ratio < v) { min_ratio = Some(ratio); }
                }
            }
        }
        ("clear".to_string(), min_clearance, min_ratio)
    }).collect::<Vec<_>>())) ;
    Ok(results)
}

// Separate multiply/add operations preserve the reference affine rounding.
#[pyfunction]
fn cpu_geometry_features() -> Vec<&'static str> {
    let mut features = vec!["portable"];
    #[cfg(target_arch = "x86_64")]
    {
        if std::is_x86_feature_detected!("sse2") { features.push("sse2"); }
        if std::is_x86_feature_detected!("avx") { features.push("avx"); }
        if std::is_x86_feature_detected!("avx2") { features.push("avx2"); }
    }
    #[cfg(target_arch = "aarch64")]
    if std::arch::is_aarch64_feature_detected!("neon") { features.push("neon"); }
    features
}

// Runtime dispatch; no global target-cpu setting and no fused multiply-add.
#[cfg(target_arch = "x86_64")]
#[target_feature(enable = "avx2")]
unsafe fn affine_avx2(xs: &[f64], ys: &[f64], k: [f64; 6], out: &mut Vec<(f64,f64)>) -> usize {
    use std::arch::x86_64::*;
    let [a,b,c,d,e,f] = k;
    let mut i = 0;
    while i + 4 <= xs.len() {
        let x = _mm256_loadu_pd(xs.as_ptr().add(i));
        let y = _mm256_loadu_pd(ys.as_ptr().add(i));
        let u = _mm256_add_pd(_mm256_add_pd(_mm256_mul_pd(x,_mm256_set1_pd(a)),_mm256_mul_pd(y,_mm256_set1_pd(b))),_mm256_set1_pd(c));
        let v = _mm256_add_pd(_mm256_add_pd(_mm256_mul_pd(x,_mm256_set1_pd(d)),_mm256_mul_pd(y,_mm256_set1_pd(e))),_mm256_set1_pd(f));
        let mut uu = [0.0;4]; let mut vv = [0.0;4];
        _mm256_storeu_pd(uu.as_mut_ptr(),u); _mm256_storeu_pd(vv.as_mut_ptr(),v);
        for j in 0..4 { out.push((uu[j],vv[j])); }
        i += 4;
    }
    i
}
#[cfg(target_arch = "aarch64")]
#[target_feature(enable = "neon")]
unsafe fn affine_neon(xs: &[f64], ys: &[f64], k: [f64;6], out: &mut Vec<(f64,f64)>) -> usize {
    use std::arch::aarch64::*;
    let [a,b,c,d,e,f] = k;
    let mut i = 0;
    while i + 2 <= xs.len() {
        let x = vld1q_f64(xs.as_ptr().add(i)); let y = vld1q_f64(ys.as_ptr().add(i));
        let u = vaddq_f64(vaddq_f64(vmulq_n_f64(x,a),vmulq_n_f64(y,b)),vdupq_n_f64(c));
        let v = vaddq_f64(vaddq_f64(vmulq_n_f64(x,d),vmulq_n_f64(y,e)),vdupq_n_f64(f));
        let mut uu = [0.0;2]; let mut vv = [0.0;2];
        vst1q_f64(uu.as_mut_ptr(),u); vst1q_f64(vv.as_mut_ptr(),v);
        for j in 0..2 { out.push((uu[j],vv[j])); }
        i += 2;
    }
    i
}
#[pyfunction]
fn geometry_backend() -> &'static str {
    if std::env::var("RF_GEOMETRY_SIMD").as_deref() != Ok("1") { return "portable"; }
    #[cfg(target_arch = "x86_64")]
    if std::is_x86_feature_detected!("avx2") { return "avx2"; }
    #[cfg(target_arch = "aarch64")]
    if std::arch::is_aarch64_feature_detected!("neon") { return "neon"; }
    "portable"
}
#[pyfunction]
fn affine_pixels(xs: Vec<f64>, ys: Vec<f64>, a: f64, b: f64, c: f64,
                 d: f64, e: f64, f: f64) -> PyResult<Vec<(f64, f64)>> {
    if xs.len() != ys.len() || xs.len() > 2048 {
        return Err(pyo3::exceptions::PyValueError::new_err("invalid affine batch size"));
    }
    let mut out = Vec::with_capacity(xs.len());
    let mut i = 0;
    let backend = geometry_backend();
    #[cfg(target_arch = "x86_64")]
    if backend == "avx2" { i = unsafe { affine_avx2(&xs,&ys,[a,b,c,d,e,f],&mut out) }; }
    #[cfg(target_arch = "aarch64")]
    if backend == "neon" { i = unsafe { affine_neon(&xs,&ys,[a,b,c,d,e,f],&mut out) }; }
    for j in i..xs.len() { let x=xs[j]; let y=ys[j]; out.push((x*a+y*b+c,x*d+y*e+f)); }
    Ok(out)
}

#[pymodule]
fn _meshcore_rf_native(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(affine_pixels, m)?)?;
    m.add_function(wrap_pyfunction!(geometry_backend, m)?)?;
    m.add_function(wrap_pyfunction!(cpu_geometry_features, m)?)?;
    m.add_function(wrap_pyfunction!(evaluate_profile, m)?)?;
    m.add_function(wrap_pyfunction!(evaluate_profiles_batch, m)?)?;
    Ok(())
}
