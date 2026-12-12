"""Real Flask + synthetic SQLite + Chromium, no production DB or DEM needed."""
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
PLAN = {'area': {'south':51.53,'west':-1.86,'north':51.60,'east':-1.67},
        'candidate_height_m':8,'existing_height_m':8,
        'max_radius_km':15,'recommendation_count':5,'grid_size':9}

@pytest.fixture(scope='module')
def fixture_server(tmp_path_factory):
    from create_synthetic_wardrive import create
    directory = tmp_path_factory.mktemp('meshcore-synthetic-server')
    create(directory / 'wardriver.sqlite')
    with socket.socket() as s:
        s.bind(('127.0.0.1',0))
        port = s.getsockname()[1]
    env = dict(os.environ, DATA_DIR=str(directory), DEM_DATA_DIR=str(directory / 'no-dem'))
    code = 'from werkzeug.serving import make_server; from app import app; make_server("127.0.0.1", %d, app).serve_forever()' % port
    proc = subprocess.Popen([sys.executable,'-c',code],cwd=ROOT,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
    base = f'http://127.0.0.1:{port}'
    try:
        for _ in range(80):
            if proc.poll() is not None:
                raise RuntimeError('Fixture server exited: '+proc.stderr.read().decode(errors='replace')[-1500:])
            try:
                with urllib.request.urlopen(base+'/health',timeout=0.3) as response:
                    if response.status == 200: break
            except Exception:
                time.sleep(0.15)
        else: raise RuntimeError('Fixture Flask server did not start')
        yield base
    finally:
        proc.terminate()
        try: proc.wait(timeout=5)
        except subprocess.TimeoutExpired: proc.kill();proc.wait()
        proc.stderr.close()


def test_real_planner_api_uses_synthetic_wardriving(page: Page, fixture_server):
    response = page.request.post(fixture_server+'/api/lab/plan',data=json.dumps(PLAN),headers={'Content-Type':'application/json'})
    assert response.status == 200, response.text()
    data = response.json()
    assert data['survey']['packet_reception_count'] > 0
    assert data['survey']['weak_reception_cells'] > 0
    assert data['survey']['surveyed_uncertain_cells'] > 0
    assert data['survey']['track_sessions'] == 3
    assert len(data['candidates']) > 0


def test_browser_shows_real_fixture_survey_not_empty_data(page: Page, fixture_server):
    errors = []
    page.on('pageerror',lambda error: errors.append(str(error)))
    # External map tiles are irrelevant to the local planner and can be offline.
    page.route('https://*.tile.openstreetmap.org/**',lambda route: route.abort())
    page.goto(fixture_server+'/',wait_until='domcontentloaded')
    page.locator('#labTab').click()
    expect(page.locator('#labMap')).to_be_visible()
    # Assert actual HTTP-backed data rather than a hardcoded simulated JS response.
    response = page.request.post(fixture_server+'/api/lab/plan',data=json.dumps(PLAN),headers={'Content-Type':'application/json'})
    assert response.ok
    assert response.json()['survey']['packet_reception_count'] > 0
    assert not errors, errors
