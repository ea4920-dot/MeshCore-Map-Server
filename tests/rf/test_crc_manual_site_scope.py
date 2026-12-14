import ast
from pathlib import Path
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock
import sys


def test_manual_site_scope_cleanup_on_early_return(monkeypatch):
    tree = ast.parse(Path('planning/site_assessment.py').read_text())
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'assess_site')
    fn.decorator_list = []
    events = []
    @contextmanager
    def scope():
        events.append('enter')
        try:
            yield
        finally:
            events.append('exit')
    busy = Mock()
    busy.acquire.return_value = True
    busy.release.side_effect = lambda: events.append('release')
    monkeypatch.setitem(sys.modules, 'planning.planner_endpoint', SimpleNamespace(_busy=busy))
    monkeypatch.setitem(sys.modules, 'planning.assessment_service', SimpleNamespace(network_scenario=None, load_calibration_packets=None, calibrate_existing_profiles=None, _RequestProfileCache=None))
    monkeypatch.setitem(sys.modules, 'network.current_evidence', SimpleNamespace(load_bounded_observations=None))
    monkeypatch.setitem(sys.modules, 'planning.repeater_planner', SimpleNamespace(_valid_directory_positions=None, _los_analysis=None))
    monkeypatch.setitem(sys.modules, 'rf.crc_engine_config', SimpleNamespace(native_site_scope=scope))
    monkeypatch.setitem(sys.modules, 'rf.coverage_screening', SimpleNamespace(screen_radio_path=None))
    monkeypatch.setitem(sys.modules, 'rasterio.warp', SimpleNamespace(transform_bounds=None))
    ns = dict(request=SimpleNamespace(is_json=True, content_length=100, get_json=lambda: dict(lat=51,lon=-1,height=12,gain=3)), _assessment_number=lambda value,*args:value, os=SimpleNamespace(environ={'RF_PROPAGATION_MODEL':'crc_p1812'}), jsonify=lambda **kw:kw, _open_dem=lambda _: ([],None,'missing'), dem_directory=lambda:None)
    exec(compile(ast.Module(body=[fn],type_ignores=[]), 'app.py','exec'),ns)
    kwargs = {arg.arg: ns.get(arg.arg) for arg in fn.args.kwonlyargs}
    assert ns['assess_site'](**kwargs)[1] == 422
    assert events == ['enter','exit','release']
