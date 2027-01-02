"""Active wardriving: discovery replies name repeaters, probes become squares."""
from datetime import datetime, timezone
import json

import pytest

import app as server_module
from coverage import build_index, classify, decode_discovery_reply

KEY = 'a1b2c3d4e5f60718' + '0' * 48
OTHER = 'a1ffffffffffffff' + '1' * 48
TAG = '0a0b0c0d'
NOW = datetime.now(timezone.utc).isoformat()
HERE = {'lat': 51.5600, 'lon': -1.7800}


def reply(snr='14', key=KEY[:16], start='2e0092'):
    return start + snr + TAG + key


def test_reply_names_its_repeater_and_carries_the_uplink():
    assert decode_discovery_reply(reply()) == {
        'key_prefix': KEY[:16], 'tag': TAG, 'uplink_snr': 5.0}
    assert decode_discovery_reply(reply(snr='f6'))['uplink_snr'] == -2.5
    assert decode_discovery_reply(reply(key=KEY))['key_prefix'] == KEY[:16]
    # The app stores packets as spaced hex.
    assert decode_discovery_reply(bytes.fromhex(reply()).hex(' '))['tag'] == TAG
    index = build_index([{'public_key': KEY}, {'public_key': OTHER}])
    assert classify(reply(), index) == {
        'evidence': 'likely', 'repeater_key': KEY, 'width': 8}


def test_unknown_repeater_is_not_guessed():
    result = classify(reply(key='99' * 8), build_index([{'public_key': KEY}]))
    assert (result['evidence'], result['repeater_key']) == ('unknown', None)


@pytest.mark.parametrize('payload', [
    '2e008004' + TAG,                    # a request
    '2e008104' + TAG,                    # a request for short IDs
    '2e0192aa14' + TAG + KEY[:16],       # not zero-hop
    reply(key=KEY[:14]),                 # cut short
    reply(start='2e0091'),               # a companion, not a repeater
    '', None, 'zz',
])
def test_other_packets_are_not_replies(payload):
    assert decode_discovery_reply(payload) is None


def test_flood_packets_classify_as_before():
    index = build_index([{'public_key': KEY}])
    assert classify('1101a1ffff', index) == {
        'evidence': 'likely', 'repeater_key': KEY, 'width': 1}


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.setattr(server_module, 'DB', tmp_path / 'wardriver.sqlite')
    monkeypatch.setattr(server_module, 'TOKEN', 'token')
    server_module.init()
    with server_module.connect() as db:
        db.execute('INSERT INTO repeaters(public_key,name,lat,lon) VALUES(?,?,?,?)',
                   (KEY, 'Hill', 51.6, -1.8))
    return server_module


def probe(n=1, answered=False, **place):
    replies = [{'key_prefix': KEY[:16], 'uplink_snr': 5.0, 'snr': -3.25, 'rssi': -101}]
    return {'tag': f'{n:08x}', 'timestamp': NOW, 'accuracy_m': 5, **HERE, **place,
            'replies': replies if answered else []}


def upload(server, sid='drive', packets=(), **extra):
    return server.app.test_client().post(
        '/api/sessions', headers={'Authorization': 'Bearer token'},
        json={'session_id': sid, 'packets': list(packets), 'track': [], **extra})


def squares(server, query=''):
    response = server.app.test_client().get('/api/probes' + query)
    assert response.status_code == 200
    return response.get_json()['squares']


def test_an_answer_makes_a_square_two_way(server):
    assert upload(server, probes=[probe(1), probe(2, answered=True)]).status_code == 201
    [square] = squares(server)
    assert (square['asked'], square['answered'], square['status']) == (2, 1, 'two_way')
    assert square['repeaters'] == [{'public_key': KEY, 'name': 'Hill', 'uplink_snr': 5.0}]
    assert square['lat'] == pytest.approx(HERE['lat'], abs=.001)


def test_no_answer_becomes_a_likely_dead_spot_only_after_three_tries(server):
    upload(server, probes=[probe(1), probe(2)])
    assert squares(server)[0]['status'] == 'no_answer'
    upload(server, 'second', probes=[probe(3)])
    assert squares(server)[0]['status'] == 'likely_dead'


def test_hearing_anything_there_rules_out_a_dead_spot(server):
    heard = {'timestamp': NOW, **HERE, 'rssi': -110, 'snr': -4, 'payload_hex': '1101a1ffff'}
    upload(server, packets=[heard], probes=[probe(n) for n in range(1, 5)])
    assert squares(server)[0]['status'] == 'heard_only'


def test_choosing_a_drive_counts_only_that_drive(server):
    heard = {'timestamp': NOW, **HERE, 'rssi': -110, 'snr': -4, 'payload_hex': '1101a1ffff'}
    upload(server, 'answered', probes=[probe(1, answered=True)])
    upload(server, 'heard', packets=[heard], probes=[probe(2)])
    upload(server, 'silent', probes=[probe(3)])
    assert squares(server)[0]['asked'] == 3
    found = {sid: squares(server, '?session=' + sid) for sid in ('answered', 'heard', 'silent', 'none')}
    assert [found[sid][0]['status'] for sid in ('answered', 'heard', 'silent')] == [
        'two_way', 'heard_only', 'no_answer']
    assert all(found[sid][0]['asked'] == 1 for sid in ('answered', 'heard', 'silent'))
    assert found['silent'][0]['repeaters'] == []
    assert found['none'] == []


def test_choosing_a_period_leaves_out_older_checks(server):
    old = {**probe(1), 'timestamp': '2020-01-01T00:00:00.000Z'}
    upload(server, probes=[old, probe(2)])
    assert squares(server, '?period=all')[0]['asked'] == 2
    assert squares(server, '?period=7')[0]['asked'] == 1


def test_a_bad_filter_is_refused(server):
    assert server.app.test_client().get('/api/probes?period=1').status_code == 400


def test_places_100_m_apart_are_separate_squares(server):
    upload(server, probes=[probe(1), probe(2, lat=51.5630)])
    assert len(squares(server)) == 2


def test_uploads_without_probes_are_unchanged(server):
    response = upload(server)
    assert response.status_code == 201
    assert response.get_json() == {
        'status': 'saved', 'session_id': 'drive', 'packets': 0, 'track': 0}
    assert squares(server) == []


def test_sending_a_drive_twice_counts_once(server):
    body = [probe(1, answered=True)]
    assert upload(server, probes=body).status_code == 201
    assert upload(server, probes=body).get_json()['status'] == 'already_exists'
    assert squares(server)[0]['asked'] == 1


@pytest.mark.parametrize('bad', [
    'no', [1], [{}],
    [probe(1, lat=91)], [probe(1, lat=None)], [{**probe(1), 'tag': 'xyz'}],
    [probe(1), probe(1)],
    [{**probe(1), 'replies': 'x'}],
    [{**probe(1), 'replies': [{'key_prefix': 'zz', 'uplink_snr': 1}]}],
    [{**probe(1), 'replies': [{'key_prefix': KEY[:16], 'uplink_snr': 'loud'}]}],
    [probe(n) for n in range(2001)],
])
def test_bad_probes_are_refused_and_nothing_is_saved(server, bad):
    assert upload(server, probes=bad).status_code == 400
    with server.connect() as db:
        assert db.execute('SELECT COUNT(*) FROM sessions').fetchone()[0] == 0
        assert db.execute('SELECT COUNT(*) FROM probes').fetchone()[0] == 0


def test_the_answer_gives_away_no_times_or_drives(server):
    upload(server, 'someones-drive', probes=[probe(1, answered=True)])
    text = json.dumps(squares(server))
    assert 'someones-drive' not in text and NOW[:10] not in text and '00000001' not in text


def test_the_new_module_is_in_the_docker_image():
    dockerfile = (server_module.Path(server_module.__file__).parent / 'Dockerfile').read_text()
    assert 'COPY active_probes.py .' in dockerfile


def test_the_key_gives_the_number_of_tries_the_server_uses():
    from pathlib import Path
    from active_probes import DEAD_AFTER_UNANSWERED
    script = (Path(__file__).parents[1] / 'static/js/two-way-checks.js').read_text()
    assert f'No reply in {DEAD_AFTER_UNANSWERED} or more tries here' in script


def test_the_map_has_a_two_way_layer_that_is_off_by_default(server):
    page = server.app.test_client().get('/').get_data(as_text=True)
    assert '<input type="checkbox" id="twoWayLayer">' in page
    assert page.index('js/reception-map.js') < page.index('js/two-way-checks.js')
