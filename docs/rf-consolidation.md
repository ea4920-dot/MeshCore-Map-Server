# RF consolidation: native terrain routing

With `RF_CRC_ENGINE=full`, both RF path analysis and geometric-only LOS
now obtain terrain profiles from the full CRC adapter. Geometric-only
results retain their existing schema and do not expose propagation loss.
Native missing terrain or exhausted work remains unknown; there is no
fallback to the original DEM sampler in this route.

This is a migration checkpoint, not removal of the legacy engine. The
native point adapter currently calculates propagation even for geometric
checks, and retains its 250 m to 200 km supported path range. Shorter or
longer geometric paths therefore become unassessed in full mode. Native
terrain resolution and geometric results need comparison on real terrain.

Original DEM access remains necessary for candidate elevations, terrain
extent, hillshade, legacy/strict modes and other callers. Do not delete
Rasterio, the old CRC bridge or Rust until these dependencies and native
ARM64 performance have been validated. No deployment defaults change.

Validation: run the strict regression suite and native routing tests, then
build the release candidate locally and test native mode with prepared DEM
under two CPUs and 1 GiB. A strict-mode pass is not native validation.
