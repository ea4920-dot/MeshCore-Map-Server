//! Pure LOS/Fresnel numerical kernel. DEM reads, budget charging, ranking and
//! validation stay in the existing Python implementation.
use pyo3::prelude::*;
use std::time::{Duration, Instant};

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

#[pymodule]
fn _meshcore_rf_native(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(evaluate_profile, m)?)?;
    Ok(())
}
