"""Raw survey tracks must not be readable without the upload token."""
from pathlib import Path
import re
from unittest.mock import patch

import pytest

import app as server

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def private_database(tmp_path):
    with patch.object(server, 'DB', tmp_path / 'wardriver.sqlite'):
        server.init()
        yield


def get(token=None):
    headers = {} if token is None else {'Authorization': f'Bearer {token}'}
    return server.app.test_client().get('/api/observations', headers=headers)


@pytest.mark.parametrize('token', [None, '', 'wrong', 'caf\u00e9'])
def test_observations_reject_missing_wrong_and_non_ascii_tokens(token):
    with patch.object(server, 'TOKEN', 'secret'):
        response = get(token)
    assert response.status_code == 401
    assert response.get_json() == {'error': 'Unauthorized'}


def test_observations_allow_the_upload_token():
    with patch.object(server, 'TOKEN', 'secret'):
        response = get('secret')
    assert response.status_code == 200
    assert isinstance(response.get_json(), list)


def test_observations_closed_when_no_token_is_configured():
    with patch.object(server, 'TOKEN', ''):
        assert get('anything').status_code == 503


def test_every_tab_keeps_a_label_on_narrow_phones():
    html = (ROOT / 'templates' / 'index.html').read_text()
    css = (ROOT / 'static' / 'css' / 'tactical-workbench.css').read_text()
    nav = re.search(r'<nav class="tabs".*?</nav>', html, re.S).group(0)
    tabs = re.findall(r'<button id="([^"]+)"', nav)
    assert len(tabs) == 3
    for tab in tabs:
        assert re.search(rf"#{tab}::after \{{ content: '[^']+'", css), tab
