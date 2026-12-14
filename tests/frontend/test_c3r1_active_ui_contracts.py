"""C3-R1 active website contracts. Source checks supplement Playwright tests."""
import pytest
from c3r1_ui_contracts import assert_contract, assert_document_structure, assert_path_kind_behaviour, assert_overlay_draw_behaviour

@pytest.mark.parametrize('contract', [
    'single_planner','ranking','weighting','uncertainty','local_coverage',
    'backhaul','paths','overlay','clear','stale','failure','site_coords',
    'selection','manual_bounds','settings','radio','layers','legend',
    'legend_colors','reception','mobile','no_auto','directory','no_legacy',
    'terrain','no_unverified_pass',
])
def test_current_public_ui_contract(contract):
    assert_contract(contract)

def test_unique_ids_and_jinja_template():
    assert_document_structure()

def test_backhaul_path_classification_executes_correctly():
    assert_path_kind_behaviour()


def test_backhaul_overlay_rendering_executes_correctly():
    assert_overlay_draw_behaviour()
