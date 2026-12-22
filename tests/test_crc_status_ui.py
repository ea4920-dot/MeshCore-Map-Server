import shutil
import subprocess
from pathlib import Path
import pytest


def test_rf_status_reporting():
    node = shutil.which('node')
    if not node:
        pytest.skip('Node.js required for frontend contract')
    source = (Path(__file__).resolve().parents[1] / 'static/js/repeater-planner.js').read_text()
    helpers = source.split('(()=>{', 1)[0]
    subprocess.run([node, '-e', helpers + '''
const assert = require('node:assert/strict');
assert.equal(meshcoreRfStatusLabel('native_rf_busy'), 'RF engine temporarily busy');
assert.equal(meshcoreRfStatusLabel('native_terrain_missing'), 'Terrain data unavailable');
assert.equal(meshcoreRfStatusLabel('constructor'), 'constructor');
assert.equal(meshcoreRfAssessmentNotice(null), '');
assert.equal(meshcoreRfAssessmentNotice({computation_limits:{status:'not_reached'}}), '');
assert.equal(meshcoreRfAssessmentNotice({computation_limits:{status:'terrain_work_budget_exhausted'},per_reason_diagnostic_counts:{assessment:{work_budget_exhausted:2},screening:{unknown:{native_terrain_missing:3},unassessed:{native_rf_busy:0}}}}), 'stopped at the calculation limit; Terrain data unavailable');
'''], check=True)
