import unittest
from unittest.mock import patch
import planning.repeater_planner as planner


class ObservedRepeaterTests(unittest.TestCase):
    AREA = {'south': 51.0, 'north': 52.0, 'west': -2.0, 'east': -1.0}
    KEY = 'a' * 64
    DIRECTORY = [{'public_key': KEY, 'name': 'Test repeater', 'lat': 51.5, 'lon': -1.5}]

    def row(self, session='drive-1', lat=51.5, payload='01'):
        return {'kind': 'packet', 'session_id': session, 'ts': '2026-12-01T10:00:00Z',
                'lat': lat, 'lon': -1.5, 'rssi': -105, 'payload_hex': payload, 'node_id': 'node'}

    def test_deduplicates_and_counts_sessions(self):
        rows = [self.row(), self.row(), self.row('drive-2', payload='02'), self.row(lat=53)]
        with patch.object(planner, 'build_index', return_value=object()), patch.object(
            planner, 'classify', return_value={'evidence': 'unique', 'repeater_key': self.KEY}
        ):
            result = planner.summarize_observed_repeaters(rows, self.DIRECTORY, self.AREA)
        self.assertEqual(result['repeaters'][0]['unique_last_hop_observations'], 2)
        self.assertEqual(result['repeaters'][0]['survey_sessions'], 2)
        self.assertEqual(result['duplicate_observations'], 1)
        self.assertEqual(result['status'], 'available_for_scanned_batch')

    def test_ambiguous_not_attributed(self):
        with patch.object(planner, 'build_index', return_value=object()), patch.object(
            planner, 'classify', return_value={'evidence': 'ambiguous', 'repeater_key': None}
        ):
            result = planner.summarize_observed_repeaters([self.row()], self.DIRECTORY, self.AREA, scan_capped=True)
        self.assertEqual(result['repeaters'], [])
        self.assertEqual(result['ambiguous_observations'], 1)
        self.assertEqual(result['status'], 'partial')

    def test_no_packet_evidence_does_not_imply_inactivity(self):
        with patch.object(planner, 'build_index', return_value=object()):
            result = planner.summarize_observed_repeaters([], self.DIRECTORY, self.AREA)
        self.assertEqual(result['repeaters'], [])
        self.assertIn('not proof of inactivity', result['note'])


if __name__ == '__main__':
    unittest.main()
