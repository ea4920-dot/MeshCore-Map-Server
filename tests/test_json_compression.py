"""Map data is compressed for browsers that accept it, and unchanged otherwise."""
import gzip
import json
import os
import tempfile

_tmp = tempfile.TemporaryDirectory(prefix='meshcore-compression-')
os.environ.setdefault('DATA_DIR', _tmp.name)

import app as server


def _client(tmp_path, monkeypatch):
    monkeypatch.setattr(server, 'DB', tmp_path / 'wardriver.sqlite')
    server.init()
    with server.connect() as db:
        db.execute("INSERT INTO sessions(id,created_at,source,packets,track) VALUES('drive','2026-01-01T00:00:00Z','test',200,0)")
        db.executemany('''INSERT INTO observations(session_id,kind,ts,lat,lon,rssi,snr,accuracy,payload_hex)
                          VALUES('drive','packet','2026-01-01T00:00:00Z',51.5,-1.5,-95,2,5,NULL)''', [()] * 200)
    return server.app.test_client()


def test_large_json_is_compressed_only_when_accepted(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    plain = client.get('/api/coverage')
    assert 'Content-Encoding' not in plain.headers
    packed = client.get('/api/coverage', headers={'Accept-Encoding': 'gzip, br', 'Origin': server.ORIGIN})
    assert packed.headers['Content-Encoding'] == 'gzip'
    assert int(packed.headers['Content-Length']) == len(packed.data) < len(plain.data) / 5
    assert json.loads(gzip.decompress(packed.data)) == plain.get_json()
    assert {'accept-encoding', 'origin'} <= {v.strip().lower() for v in packed.headers['Vary'].split(',')}
    assert 'Content-Encoding' not in client.get('/api/coverage', headers={'Accept-Encoding': 'gzip;q=0'}).headers


def test_small_and_failed_replies_are_left_alone(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    for path in ('/health', '/api/coverage?period=31', '/'):
        assert 'Content-Encoding' not in client.get(path, headers={'Accept-Encoding': 'gzip'}).headers
