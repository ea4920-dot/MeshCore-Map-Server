from pathlib import Path
import re
import subprocess

HTML = Path(__file__).resolve().parents[1] / 'templates' / 'index.html'


def test_overlay_manager_wired_to_site_lifecycle():
    from c3r1_ui_contracts import assert_contract
    assert_contract("overlay")


def test_overlay_manager_selective_clear_and_unknown_names():
    from c3r1_ui_contracts import assert_overlay_draw_behaviour
    assert_overlay_draw_behaviour()
