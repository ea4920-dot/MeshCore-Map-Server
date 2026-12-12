import ast
from pathlib import Path
import os
from types import SimpleNamespace
import pytest

ROOT = Path(__file__).resolve().parents[1]

@pytest.mark.parametrize('directory,loaded,expected', [('', True, 'not configured'), ('/itu-maps', True, 'maps loaded'), ('/itu-maps', False, 'incomplete or unreadable')])
def test_optional_map_loader(monkeypatch, capsys, directory, loaded, expected):
    path = ROOT / 'vendor/crc-full/python-wrapper/crc_covlib/simulation.py'
    tree = ast.parse(path.read_text())
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == '_load_covlib_library')
    calls = []
    def load_maps(value):
        calls.append(value)
        return loaded
    lib = SimpleNamespace(SetITUProprietaryDataDirectory=load_maps)
    monkeypatch.setenv('RF_CRC_ITU_MAP_DIR', directory)
    ns = dict(os=os, sys=SimpleNamespace(maxsize=2**63-1, platform='linux'), __file__=str(path), ctypes=SimpleNamespace(CDLL=lambda _: lib), _set_args_and_return_ctypes=lambda _: None)
    exec(compile(ast.Module(body=[fn], type_ignores=[]), str(path), 'exec'), ns)
    result = ns['_load_covlib_library']()
    assert calls == ([os.fsencode(directory)] if directory else [])
    assert result is (None if directory and not loaded else lib)
    assert expected in capsys.readouterr().out
