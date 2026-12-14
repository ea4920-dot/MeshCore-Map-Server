# C3-Q — Mobile layout (staging-only)

This is a **CSS-only** update for the committed C3-P planner (`0c2d592`). It keeps the desktop UI, ranking, RF assessment, backhaul and data flow unchanged.

## Mobile changes

- Map status becomes a readable strip above the map.
- Select area / Clear area / Find best locations become full-width controls **below** the map, rather than covering it on narrow screens.
- Map layers and legend remain compact, collapsible overlays.
- Settings, recommendation cards and backhaul details stack vertically and wrap long text.
- Reception Map header, tabs, session selector and repeater search fit narrow screens.
- Includes responsive widths down to 320px and short landscape viewports.

## Install on Mac

From your project directory, on `feature/c3o-consolidated-planner`:

```sh
unzip -o ~/Downloads/meshcore-C3Q-mobile.zip -d .
python3 apply_c3q_mobile.py
DATA_DIR="$PWD/data" python3 -m pytest -q tests/test_c3q_mobile_contract.py
```

The installer refuses to change an unfamiliar template and makes a timestamped backup. Re-running it after installation does nothing.

## Browser validation

Rebuild and restart **only your local staging** image/container, as before. Then:

```sh
C3P_BASE_URL=http://127.0.0.1:8081 \
DATA_DIR="$PWD/staging-c3p/data" \
python3 -m pytest -v browser_tests/test_c3q_mobile.py
```

The browser suite checks 320, 375, 390 and 667px layouts, horizontal overflow, area controls, map layers, legend and the reception Map tab. These tests deliberately do not run costly RF assessments; retain the existing C3-P Playwright tests for that workflow.

Run `git diff --check` and inspect on a real phone if available. **Do not commit or deploy to the live server** until both the new mobile tests and existing desktop tests pass.
