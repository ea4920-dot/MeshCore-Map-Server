from pathlib import Path
import unittest

HTML = Path(__file__).resolve().parents[1] / 'templates' / 'index.html'


class PairMapFocusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = HTML.read_text(encoding='utf-8')

    def test_difference_legend_has_all_four_classes(self):
        for label in ('Original only', 'New only', 'Both pass', 'Unresolved'):
            self.assertIn(label, self.html)
        self.assertIn('id="stageBPairDifferenceLegend"', self.html)

    def test_difference_layer_does_not_intercept_clicks(self):
        self.assertIn("style.pointerEvents='none'", self.html)
        self.assertIn("pane:'stageBPairDifferencePane',interactive:false", self.html)

    def test_quiet_mode_restores_existing_visibility(self):
        self.assertIn('stageBPairQuietSnapshot', self.html)
        self.assertIn('stageBPairRestoreMap()', self.html)
        self.assertIn("labMap.hasLayer(layers[name])", self.html)
        self.assertIn('if(visible)layers[name].addTo(labMap)', self.html)
        self.assertIn("for(const name of stageBPairQuietLayers)labMap.removeLayer(layers[name])", self.html)

    def test_changes_and_reset_clear_comparison_mode(self):
        self.assertIn('stageBPairRestoreMap();stageBPairLayer.clearLayers();++stageBPairVersion', self.html)
        self.assertIn('stageBPairRestoreMap();\n  ++stageBPairVersion;', self.html)
        self.assertIn("if(mode==='difference'&&stageBPairCells.some(c=>c.geometry))", self.html)


if __name__ == '__main__':
    unittest.main()
