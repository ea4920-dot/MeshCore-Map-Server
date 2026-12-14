from frontend_contract_source import combined_source
from pathlib import Path


def test_d4_context_visible_without_altering_rank_display():
    html = combined_source()
    assert "function d4ContextText(site)" in html
    assert "NOT proposed-site RF proof" in html
    assert "evidence.textContent=d4ContextText(site)" in html
    assert "Nearby reception evidence" in html
    assert "details.append(summary,evidence)" in html
    assert "popup.append(details)" in html
    assert "site.rank" in html
    assert "D4 nearby evidence is sampled and incomplete" in html


def test_d4_is_packaged_in_docker():
    docker = (Path(__file__).resolve().parents[2] / "Dockerfile").read_text()
    assert "COPY planning/reception_context.py ./planning/" in docker
