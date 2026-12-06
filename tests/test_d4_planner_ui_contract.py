from pathlib import Path


def test_d4_context_visible_without_altering_rank_display():
    html = (Path(__file__).resolve().parents[1] / "templates/index.html").read_text()
    assert "function d4ContextText(site)" in html
    assert "NOT proposed-site RF proof" in html
    assert "d4ContextText(site)+' · select to screen backhaul'" in html
    assert "site.rank" in html
    assert "D4 nearby evidence is sampled and incomplete" in html


def test_d4_is_packaged_in_docker():
    docker = (Path(__file__).resolve().parents[1] / "Dockerfile").read_text()
    assert "COPY stage_d4_planner_evidence.py ." in docker
