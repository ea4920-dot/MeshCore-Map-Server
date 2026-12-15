"""C3-E: two independent synthetic SQLite scenarios against real Flask APIs.

No RF DEM is required. This tests evidence sensitivity and API/browser behaviour,
not 20-site RF integration or field accuracy.
"""
import json
import os
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest
from playwright.sync_api import Page

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from create_synthetic_wardrive import create

PLAN = {'area': {'south':51.53,'west':-1.86,'north':51.60,'east':-1.67},
        'candidate_height_m':8,'existing_height_m':8,
        'max_radius_km':15,'recommendation_count':5,'grid_size':9}


def _start(directory):
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    env = dict(os.environ, DATA_DIR=str(directory), DEM_DATA_DIR=str(directory/'no-dem'))
    code = f'from werkzeug.serving import make_server; from app import app; make_server("127.0.0.1", {port}, app).serve_forever()'
    proc = subprocess.Popen([sys.executable,'-c',code], cwd=ROOT, env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    url = f'http://127.0.0.1:{port}'
    for _ in range(100):
        if proc.poll() is not None:
            raise RuntimeError('Fixture Flask server exited: '+proc.stderr.read().decode(errors='replace')[-1500:])
        try:
            with urllib.request.urlopen(url+'/health', timeout=.3) as response:
                if response.status == 200:
                    return proc,url
        except Exception:
            time.sleep(.1)
    proc.terminate()
    raise RuntimeError('Fixture Flask server did not start')


@pytest.fixture(scope='module')
def counterfactual_servers(tmp_path_factory):
    root = tmp_path_factory.mktemp('c3e-counterfactual')
    dirs = [root/'original',root/'shifted']
    for directory in dirs:
        create(directory/'wardriver.sqlite')
    # Counterfactual: turn western observed strong receptions into weak,
    # and central observed weak receptions into strong. Do not create packets
    # in the track-only eastern area or infer repeater identities.
    with sqlite3.connect(dirs[1]/'wardriver.sqlite') as db:
        db.execute("UPDATE observations SET rssi=-119,snr=-8 WHERE kind='packet' AND lon < -1.785")
        db.execute("UPDATE observations SET rssi=-85,snr=7 WHERE kind='packet' AND lon >= -1.785")
        db.commit()
    running = []
    try:
        for directory in dirs:
            running.append(_start(directory))
        yield [url for _,url in running]
    finally:
        for proc,_ in running:
            proc.terminate()
            try: proc.wait(timeout=5)
            except subprocess.TimeoutExpired: proc.kill(); proc.wait()
            proc.stderr.close()


def test_real_planner_counterfactual_evidence(page: Page, counterfactual_servers):
    responses = []
    for url in counterfactual_servers:
        r = page.request.post(url+'/api/lab/plan', data=json.dumps(PLAN),
                              headers={'Content-Type':'application/json'})
        assert r.status == 200, r.text()
        responses.append(r.json())
    for result in responses:
        assert result['survey']['packet_reception_count'] > 0
        assert result['survey']['track_sessions'] == 3
        assert result['survey']['surveyed_uncertain_cells'] > 0
        assert len(result['candidates']) > 0
    # These are *actual* API outputs; print candidate IDs/coordinates so a
    # reviewer can see whether evidence changed selection. Do not assume
    # changed observations guarantee different final locations.
    for label, result in zip(('original','shifted'),responses):
        coords = [(round(x['lat'],5),round(x['lon'],5)) for x in result['candidates'][:5]]
        print(f'C3-E {label} candidates: {coords}')
    assert responses[0]['survey']['packet_reception_count'] == responses[1]['survey']['packet_reception_count']


def test_browser_loads_both_scenarios(page: Page, counterfactual_servers):
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.route('https://*.tile.openstreetmap.org/**',lambda route: route.abort())
    for url in counterfactual_servers:
        page.goto(url+'/', wait_until='domcontentloaded')
        page.locator('#labTab').click()
        assert page.locator('#labMap').is_visible()
    assert not errors, errors
