from pathlib import Path

def test_fine_verification_is_separate_and_uses_same_assessment():
    from c3r1_ui_contracts import assert_contract
    assert_contract("local_coverage")
