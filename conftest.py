"""Expose relocated development helpers only during pytest runs."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
for relative in ("tests/helpers", "tools/benchmarks", "tools/validation"):
    sys.path.insert(0, str(ROOT / relative))
