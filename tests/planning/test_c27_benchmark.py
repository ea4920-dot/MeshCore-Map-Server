import json
import urllib.error
from unittest.mock import patch
import benchmark_c27

class FakeResponse:
    status = 200
    def __enter__(self): return self
    def __exit__(self, *args): return False
    def read(self): return b''

def test_benchmark_keeps_original_payload_and_modes_separate():
    payload = {'planning': {'recommendation_count': 1}, 'assessment': {'cell_size_m': 1000}}
    captured = []
    def fake_open(request, timeout):
        captured.append(json.loads(request.data))
        return FakeResponse()
    with patch.object(benchmark_c27.urllib.request, 'urlopen', fake_open), \
         patch.object(benchmark_c27.json, 'load', return_value={'ranking': {'ranked': []}, 'limits': {'screening_cell_size_m': 1000}}):
        result = benchmark_c27.benchmark('http://127.0.0.1:8080', payload, ['preliminary', 'fine_1km'], 1, 30)
    assert [p['verification_mode'] for p in captured] == ['preliminary', 'fine_1km']
    assert 'verification_mode' not in payload
    assert len(result) == 2

def test_benchmark_rejects_missing_inputs():
    try:
        benchmark_c27.benchmark('http://localhost', {'assessment': {}}, ['preliminary'], 1, 30)
    except ValueError:
        return
    assert False, 'Expected validation failure'
