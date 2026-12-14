# D3-dev.4 — Coverage confidence on Reception Map

Development-only patch for `feature/d3-coverage-confidence`, based on committed
`f555c08` plus the uncommitted D3.1–D3.3 working files.

Adds an opt-in, bounded hypothetical-site confidence endpoint and a Reception
Map overlay. No database migration, repeater confirmation, WarDriver change,
RF ranking change or production deployment is performed.

The patch installer checks SHA-256 hashes of the current `app.py`,
`templates/index.html`, `Dockerfile` and D3 modules, then backs up overwritten
files to Downloads. It adds endpoint, template, Dockerfile, tests and D3 docs.

After installation, use a **writable** `DATA_DIR` when running Python tests.
The Flask endpoint and Playwright tests require the project virtualenv on your
Mac; they are not fully executable in the patch author's limited environment.

This is an opt-in *hypothetical model*, not a map of all current repeater
coverage. The map centre and height are explicit model assumptions. A missing
packet is never a negative observation, and modelled RF pass is not verification.
