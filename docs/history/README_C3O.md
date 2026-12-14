# C3-O consolidated *experimental* planner

This package contains **only four files**: a minimal backward-compatible hook
in `benchmark_c3l.py`, a consolidated orchestrator, one CLI and its tests.
It does **not** edit `app.py`, the website, API routes, deployment files or production planner.

## Install safely

From your source checkout, after backing up your local changes:

```sh
unzip -o ~/Downloads/meshcore-C3O-consolidation.zip -d .
DATA_DIR="$PWD/data" python3 -m pytest -q tests/test_c3o_pipeline.py tests/test_c3l_fixed_optimizer.py tests/test_c3m_practical.py tests/test_c3n_antenna_gain.py
DATA_DIR="$PWD/data" python3 -m pytest -q
```

## Run on your existing synthetic inputs

```sh
DATA_DIR="$PWD/synthetic_wardrive/c3i-v2" python3 benchmark_c3o.py \
  --input synthetic_wardrive/c3i-v2-request.json \
  --database synthetic_wardrive/c3i-v2/wardriver.sqlite \
  --dem-dir data/dem --pool-size 6 --heights 5 8 12 --max-height 12 \
  --gains 3 6 --feeder-loss 0.5 --with-backhaul \
  --output c3o-small-results.json
```

One C3-L RF pass generates the **same fixed site-height assessment** for both
coverage-maximising and practical-height policies. Separate backhaul assessments
then run at each selected height. C3-N nominal gains are evaluated from those
same backhaul results without repeating DEM work.

**Important:** The 3/6 dBi gain comparison is theoretical backhaul only. It does
not change local coverage or site ranking. No vertical radiation pattern is
modelled. A screened link is *unverified*; past last-hop observations do not
prove a bidirectional connection. Actual radio configuration and licensing
requirements must be checked before relying on a prediction.

## Git and website labels (deliberately deferred)

The source ZIP contains no `.git` history, so it cannot establish local branch
status or which remote is currently configured. In your working checkout, inspect:

```sh
git status --short --branch
git remote -v
git branch -vv
git fetch --all --prune
git log --oneline --decorate -8
```

Do **not** automatically merge upstream or retag the existing deployed release.
Website's current labels are retained unchanged; rename only as part of a
separate, reviewed integration after validation.
