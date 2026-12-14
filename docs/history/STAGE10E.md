# Stage 10E — Release candidate

Install the three files at repository root. Review git diff and stage only intended source, tests, documentation and vendor source. Do not stage terrain, databases, credentials, benchmark outputs or backups. Run the full regression suite with temporary DATA_DIR. Check git diff --check and runtime dependency audit. Review git diff --cached --stat before committing. Verify vendor source and licences are staged, including required Linux static library if the build requires it (git check-ignore can diagnose exclusions).

Push a development branch. Run Publish Docker Image manually with tag network-aware-crc-v0.4.0-rc1. Wait for both architecture smoke checks and publishing.

On Intel Dockge create a NEW stack meshcore-map-rc using compose.release-candidate.yaml. Set a separate UPLOAD_TOKEN in its environment. Check port 8086 is free. Do not reuse production volume or change production stack. Start and check logs and health. Open http://SERVER:8086 locally; use HTTPS for token-bearing uploads over untrusted networks. Upload original GeoTIFF via terrain administration, restart container, check logs and terrain status. Run Site Assessment and Repeater Planner. Restart again and verify terrain reuse. No separate prepared terrain bind mount is needed.

The smoke script tests native calculation and assets, not the actual startup lifecycle. Verify that separately in Dockge. Stop the RC stack if activation fails; retain its volume for diagnosis. Production v0.3.2 remains untouched.
