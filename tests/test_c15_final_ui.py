from pathlib import Path
HTML=Path(__file__).resolve().parents[1]/'templates'/'index.html'
def test_main_results_and_survey_disclosure():
    from c3r1_ui_contracts import assert_contract
    assert_contract("weighting")

def test_legacy_tools_grouped_and_map_legend():
    from c3r1_ui_contracts import assert_contract
    assert_contract("legend")

def test_existing_interactions_remain():
    from c3r1_ui_contracts import assert_contract
    assert_contract("selection")
