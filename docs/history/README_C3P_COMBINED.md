# C3-P: Combined recommendations and compact backhaul map

This package applies on top of your **current staging checkout**; it does **not** replace
`templates/index.html` or an already modified RF assessment service with an old version.

## Included
- C3 recommendations hotfix: truthful empty-results message; wide-area screening
  at a conservative ~180-cell target; highest height at each candidate location
  before spending work on other heights.
- Smaller **26px** numbered markers.
- Thinner **1.5px, 65% opacity** red/green/grey connection lines.
- **Five nearest assessed links drawn by default**. The backhaul results list still
  shows every assessed path. An optional Map layers checkbox draws all available
  paths without running another assessment.
- Popup updated after screening to show the actual theoretical screened-path count.
- Existing zoom-12+ repeater markers, compact legend and floating controls retained.

**No new RF measurements or verification**: green paths remain theoretical and
unknown paths stay grey. Backhaul is still separate from coverage ranking.

## Install
From the project root on `feature/c3o-consolidated-planner`:

```sh
unzip -o ~/Downloads/meshcore-C3P-combined-recommendations-map.zip -d .
python3 apply_c3p_combined.py
DATA_DIR="$PWD/data" python3 -m pytest -q tests/test_c3p_combined_patch.py tests/test_c3p_planner_endpoint.py
git diff --check
docker build -t meshcore-map-server:c3p-staging .
```

The installer makes timestamped backups of each file it edits. It safely
aborts without changing any files if expected source patterns are absent.
Running it again after a successful install does nothing.

Recreate **only** `meshcore-c3p-staging` using your existing localhost 8081
Docker run configuration and its separate synthetic database. Do not use
`docker compose up` against the production Compose configuration.

## Validate
- Wide and local area search; if no completed RF options, check the explanatory status.
- Recommendations #1–#5 appear with compact pins when ranked sites exist.
- Selecting a site overlays modelled RF cells and at most five nearest
  backhaul paths. "Show all assessed paths" renders the other assessed
  paths; all backhaul diagnostics remain listed.
- Existing repeaters still appear only at zoom 12+, as before.
- Toggle paths, change selected site, clear planning area and inspect
  the status messages.
- The new assessment ordering is a screening/coverage tradeoff; compare
  output against the previous benchmark before release.

Do not commit or deploy to the friend's live server until regression
and browser checks pass.
