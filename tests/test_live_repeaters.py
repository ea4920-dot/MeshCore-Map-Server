"""Live repeater updates: kingnode's heard list, the change log and the sync loop."""

import importlib
import json
import sqlite3
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

import repeater_sync
from repeater_sync import live_repeaters, merge_repeaters, sync_live

KEY_A, KEY_B, KEY_C = "11" * 32, "22" * 32, "33" * 32
NOW = 1_800_000_000


def rep(key, name, lat=51.5, lon=-1.5):
    return {"public_key": key, "name": name, "lat": lat, "lon": lon}


def node(key, name="Heard", age=60, **extra):
    return {"public_key": key, "name": name, "type": 2, "lat": 51.6, "lon": -1.7,
            "updated_at": (NOW - age) * 1000, **extra}


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("UPLOAD_TOKEN", "secret")
    previous = sys.modules.pop("app", None)
    app = importlib.import_module("app")
    yield app.app.test_client(), tmp_path / "wardriver.sqlite"
    sys.modules.pop("app", None)
    if previous:
        sys.modules["app"] = previous


def names(answer):
    return [r["name"] for r in answer["repeaters"]]


def test_heard_list_keeps_only_recent_named_repeaters():
    heard = live_repeaters({"nodes": [
        node(KEY_A), node(KEY_B, name=""), node(KEY_C, age=8 * 86400),
        node("44" * 32, type=1), {"junk": 1}, None,
    ]}, now=NOW)
    assert [r["public_key"] for r in heard] == [KEY_A]


def test_a_position_outside_the_uk_is_ignored_but_the_name_is_kept():
    heard = live_repeaters({"nodes": [node(KEY_A, lat=-33.8, lon=151.2)]}, now=NOW)
    assert heard == [rep(KEY_A, "Heard", None, None)]


def test_phone_gets_everything_once_then_only_changes(server):
    client, db = server
    merge_repeaters(db, [rep(KEY_A, "A"), rep(KEY_B, "B")])
    first = client.get("/api/repeaters/directory").get_json()
    assert names(first) == ["A", "B"] and first["partial"] is False

    url = f"/api/repeaters/directory?since={first['cursor']}"
    assert client.get(url).get_json()["repeaters"] == []

    # Same again, plus a jitter of a few metres: nothing has changed.
    merge_repeaters(db, [rep(KEY_A, "A", 51.50003), rep(KEY_B, "B")])
    assert client.get(url).get_json()["repeaters"] == []

    merge_repeaters(db, [rep(KEY_B, "B moved", 51.7), rep(KEY_C, "C")])
    changed = client.get(url).get_json()
    assert names(changed) == ["B moved", "C"] and changed["partial"] is True
    again = client.get(f"/api/repeaters/directory?since={changed['cursor']}").get_json()
    assert again["repeaters"] == []


def test_a_cursor_from_another_database_or_nonsense_gets_the_whole_list(server):
    client, db = server
    merge_repeaters(db, [rep(KEY_A, "A")])
    for since in ("999999", "-1", "abc", "", "²", "9" * 40):
        answer = client.get("/api/repeaters/directory", query_string={"since": since}).get_json()
        assert names(answer) == ["A"] and answer["partial"] is False


def test_an_import_by_the_administrator_reaches_phones(server):
    client, db = server
    merge_repeaters(db, [rep(KEY_A, "A")])
    cursor = client.get("/api/repeaters/directory").get_json()["cursor"]
    done = client.post("/api/repeaters/import", headers={"Authorization": "Bearer secret"},
                       json=[{"type": 2, "public_key": KEY_B, "name": "Imported"}])
    assert done.status_code == 200
    assert names(client.get(f"/api/repeaters/directory?since={cursor}").get_json()) == ["Imported"]


def test_heard_name_and_position_beat_the_full_list(server):
    client, db = server
    merge_repeaters(db, [rep(KEY_A, "Old", 52.0), rep(KEY_B, "Old B", 52.0)],
                    live=[rep(KEY_A, "New", 51.6), rep(KEY_B, "New B", None, None)])
    rows = client.get("/api/repeaters/directory").get_json()["repeaters"]
    assert [(r["name"], r["latitude"]) for r in rows] == [("New", 51.6), ("New B", 52.0)]


def test_existing_database_is_upgraded_and_status_reports_both_sources(server):
    client, db = server
    with patch.object(repeater_sync, "download_live", return_value={"nodes": [
            node(KEY_A, updated_at=9e15)]}):
        sync_live(db)
    status = client.get("/api/repeaters/sync-status").get_json()
    assert status["live_last_success"] and status["live_last_count"] == 1
    assert status["last_success"] is None and status["cursor"] == 1


def test_loop_checks_live_every_time_and_the_full_list_every_six_hours(tmp_path):
    from scripts import repeater_sync_loop as module
    db = tmp_path / "wardriver.sqlite"
    db.touch()
    loop = module.SyncLoop(db, live_enabled=True)
    with patch.object(module, "sync_live", return_value=["heard"]) as live, \
            patch.object(module, "sync_repeaters") as full:
        for now in (0, 60, 6 * 3600 - 1, 6 * 3600):
            loop.tick(now)
    assert live.call_count == 4 and full.call_count == 2
    assert full.call_args.args == (db, ["heard"])


def test_loop_survives_either_source_failing(tmp_path):
    from scripts import repeater_sync_loop as module
    db = tmp_path / "wardriver.sqlite"
    db.touch()
    loop = module.SyncLoop(db, live_enabled=True)
    with patch.object(module, "sync_live", side_effect=OSError("down")) as live, \
            patch.object(module, "sync_repeaters", side_effect=OSError("down")) as full:
        for now in (0, 60, 3600):
            loop.tick(now)
    assert live.call_count == 3 and full.call_count == 2  # the full list is retried hourly


def test_other_kinds_of_node_are_dropped_while_reading_the_full_list():
    text = json.dumps([{"public_key": KEY_A, "type": 1, "params": {"x": 1}},
                       {"public_key": KEY_B, "type": 2, "params": {"x": 1}}])
    kept = json.loads(text, object_hook=repeater_sync._only_repeaters)
    assert kept == [None, {"public_key": KEY_B, "type": 2, "params": {"x": 1}}]
