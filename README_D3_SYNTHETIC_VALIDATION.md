# D3-dev.5 — Synthetic coverage comparison

**Baseline:** `54799a1` on `feature/d3-coverage-confidence`.

This is a test-only package. It adds:
- `tests/test_d3_synthetic_comparison.py` — 11 deterministic regression tests
- `scripts/d3_synthetic_comparison.py` — a readable synthetic comparison report
- `README_D3_SYNTHETIC_VALIDATION.md` — these instructions

No application, Dockerfile, database, terrain, or map files are modified.

## Coverage comparison

The four example cells demonstrate:
1. Observed + modelled: qualifying GPS-positioned packets where a hypothetical RF model passes.
2. Observed only: a received packet where the hypothetical model fails.
3. Modelled only: a theoretical pass without packets in the supplied evidence.
4. Insufficient evidence: neither a model pass nor qualifying packet evidence.

Other tests cover rotated segments, distinct survey IDs, legacy sessions, old packets, track points, missing accuracy, GPS uncertainty crossing cell boundaries, partial scans, privacy, and a Flask endpoint integration using an isolated SQLite database.

**Interpretation:** A model failure is not proof of no RF reception; a packet proves reception at the receiver position/time, not continuous coverage. A sampled or partial scan cannot prove absence. Two survey IDs do not authenticate separate physical journeys.

## Install

From the Map Server project directory:

```bash
unzip -o "$HOME/Downloads/MeshCore-Map-Server-D3-dev5.zip" -d "$HOME/Downloads/MapServer-D3-dev5"
python3 "$HOME/Downloads/MapServer-D3-dev5/apply.py" --project "$PWD" --check
python3 "$HOME/Downloads/MapServer-D3-dev5/apply.py" --project "$PWD"
```

## Run tests

Use a writable disposable directory for DATA_DIR:

```bash
D3_TEST_DATA=$(mktemp -d "$HOME/Downloads/meshcore-d3dev5.XXXXXX")
DATA_DIR="$D3_TEST_DATA" python3 -m pytest -q tests/test_d3_synthetic_comparison.py --tb=short
DATA_DIR="$D3_TEST_DATA" python3 -m pytest -q --ignore=browser_tests --tb=short
git diff --check
```

Print the synthetic comparison:

```bash
python3 scripts/d3_synthetic_comparison.py
```

No production data or Bluetooth receiver is needed.

## Local validation

- 11 new tests passed.
- 51 combined D3 targeted tests passed.
- 663 Python tests and 169 subtests passed with the supplied source in the test environment (1 dependency warning).
- The user's Mac environment still needs to run the tests.
- No deployment, commit or push is performed.
