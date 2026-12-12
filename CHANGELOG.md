# Changelog

## v0.4.0-rc1 (unreleased)

- Full CRC-Covlib P.1812 integration for AMD64 and ARM64.
- Native points-grid repeater planning and fast-area coverage assessment.
- Request-scoped simulation reuse, bounded budgets and explicit uncertainty reporting.
- Native and legacy RF profiles, with legacy rollback retained.
- Dedicated network-aware Site Assessment integration.
- Multi-architecture CI smoke checks and isolated Dockge release candidate instructions.
- Public self-hosting documentation and CRC-Covlib acknowledgement.

Development benchmarks on ARM64 Docker: 98 km planner 4.553 s (30/30 options); 20 km coverage 121 ms; network-aware Site Assessment 272 ms (three-run median). These are fixture-specific, not production guarantees. Native Intel, concurrent HTTP, calibration-heavy and browser validation remain pending; Orange Pi hardware validation is deferred until available. Automatic terrain preparation and ITU map handling remain outstanding.
