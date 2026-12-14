from flask import Flask
from stage_c3_planner_endpoint import register_c3_planner


def _client(monkeypatch, *, context=None, recommendations=None):
    monkeypatch.setattr("stage_c3_planner_endpoint._validate", lambda body, va: body)
    app = Flask(__name__)
    app.testing = True
    def runner(*args, **kwargs):
        return {"recommendations": recommendations or [
            {"rank": 1, "site_id": "A", "lat": 51.5, "lon": -1.5,
             "weighted_marginal_area_m2_equivalent": 100.0},
            {"rank": 2, "site_id": "B", "lat": 51.6, "lon": -1.6,
             "weighted_marginal_area_m2_equivalent": 80.0},
        ]}
    register_c3_planner(
        app, database_path="/missing.sqlite",
        validate_assessment=lambda x: x,
        open_terrain=lambda x: None, terrain_directory=lambda: None,
        assess_coverage=lambda *a, **kw: None, runner=runner,
        context_assessor=context or (lambda *args: {"status": "bounded_area_scan",
            "sampled": False, "recommendations": [
                {"evidence_quality": "repeated_recent_reception", "candidate_rf_verified": False},
                {"evidence_quality": "no_spatially_qualified_reception", "candidate_rf_verified": False},
            ]}),
    )
    return app.test_client()


def _post(client):
    return client.post("/api/lab/plan/c3", json={
        "planning": {"candidate_height_m": 12, "area": {
            "south": 51, "north": 52, "west": -2, "east": -1}},
        "assessment": {},
    })


def test_annotations_preserve_rank_and_scores(monkeypatch):
    result = _post(_client(monkeypatch))
    assert result.status_code == 200
    sites = result.json["recommendations"]
    assert [x["site_id"] for x in sites] == ["A", "B"]
    assert [x["weighted_marginal_area_m2_equivalent"] for x in sites] == [100, 80]
    assert sites[0]["reception_context"]["candidate_rf_verified"] is False
    assert result.json["recommendation_status"] == "modelled_not_verified"


def test_context_failure_fails_closed_without_blocking_planner(monkeypatch):
    def unavailable(*args):
        raise OSError("private database path")
    result = _post(_client(monkeypatch, context=unavailable))
    assert result.status_code == 200
    assert result.json["reception_context_summary"]["status"] == "unavailable"
    assert all(x["reception_context"]["candidate_rf_verified"] is False
               for x in result.json["recommendations"])
    assert "private database path" not in result.get_data(as_text=True)


def test_annotation_mismatch_fails_closed(monkeypatch):
    def wrong(*args):
        return {"status": "complete", "recommendations": []}
    result = _post(_client(monkeypatch, context=wrong))
    assert result.status_code == 200
    assert result.json["reception_context_summary"]["status"] == "unavailable"
