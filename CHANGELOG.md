# Changelog

## v0.4.0-rc2 (unreleased)

- Uploaded terrain is now prepared and activated automatically by the running container; a manual restart is no longer required. The website follows activation and reports when the native engine is ready.
- Terrain preparation failures no longer crash-loop the container: the previous terrain stays active, or the server starts with RF assessment disabled. Rejected uploads are moved aside instead of being retried.
- Re-activation restores the operator's RF configuration, so a server that started without terrain returns to the native CRC-Covlib engine after the first upload.
- `GET /api/terrain/activation` reports activation state, errors and the RF engine in use.
- `compose.yaml` is now a Dockge-ready stack using the published image, with `.env.example`, log rotation and an optional ITU digital maps mount. `compose.release-candidate.yaml` is replaced by it; local builds use `compose.build.yaml`.
- The release smoke test exercises managed activation of a projected (EPSG:27700) upload inside the image on both architectures.

## v0.4.0-rc1 (unreleased)

- Full CRC-Covlib P.1812 integration for AMD64 and ARM64.
- Native points-grid repeater planning and fast-area coverage assessment.
- Request-scoped simulation reuse, bounded budgets and explicit uncertainty reporting.
- Native and legacy RF profiles, with legacy rollback retained.
- Dedicated network-aware Site Assessment integration.
- Multi-architecture CI smoke checks and isolated Dockge release candidate instructions.
- Public self-hosting documentation and CRC-Covlib acknowledgement.

Development benchmarks on ARM64 Docker: 98 km planner 4.553 s (30/30 options); 20 km coverage 121 ms; network-aware Site Assessment 272 ms (three-run median). These are fixture-specific, not production guarantees. Native Intel, concurrent HTTP, calibration-heavy and browser validation remain pending; Orange Pi hardware validation is deferred until available. Automatic terrain preparation and optional ITU map loading were completed in rc2.
