"""C2.5: original and final-site paths use one Leaflet path primitive."""
from pathlib import Path
import shutil
import subprocess
import pytest

HTML = Path(__file__).resolve().parents[1] / 'templates' / 'index.html'


def test_both_candidate_modes_use_shared_path_renderer():
    from c3r1_ui_contracts import assert_contract
    assert_contract("paths")


def test_shared_renderer_preserves_original_style_and_coordinates():
    from c3r1_ui_contracts import assert_path_kind_behaviour
    assert_path_kind_behaviour()
