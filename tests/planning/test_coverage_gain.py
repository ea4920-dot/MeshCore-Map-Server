import copy
import itertools
import math
import unittest
from unittest import mock

from rf.coverage_gain import MAX_COVERAGE_GAIN_CELLS, aggregate_coverage_gain


class CoverageGainTests(unittest.TestCase):
    @staticmethod
    def cell(cell_id, area, existing, proposed):
        return {
            "cell_id": cell_id,
            "area_m2": area,
            "existing_state": existing,
            "proposed_state": proposed,
        }

    def test_explicit_no_coverage_baseline_counts_gain_but_unknown_does_not(self):
        result = aggregate_coverage_gain(
            [
                self.cell("new", 100, "fail", "pass"),
                self.cell("still-failed", 50, "fail", "fail"),
                self.cell("unknown-baseline", 20, "unknown", "pass"),
            ]
        )

        self.assertEqual(result["additional_area_m2"], 100)
        self.assertEqual(result["candidate_pass_existing_unknown_area_m2"], 20)
        self.assertEqual(result["candidate_pass_existing_unresolved_area_m2"], 20)
        after = result["modelled_coverage_after_proposal"]
        self.assertEqual(after["definite_pass_area_m2"], 120)
        self.assertEqual(after["definite_fail_area_m2"], 50)
        self.assertEqual(after["unresolved_area_m2"], 0)

    def test_overlapping_passes_are_not_double_counted(self):
        result = aggregate_coverage_gain(
            [
                self.cell("existing-only", 70, "pass", "fail"),
                self.cell("overlap", 30, "pass", "pass"),
                self.cell("candidate-only", 40, "fail", "pass"),
            ]
        )

        self.assertEqual(result["existing_modelled_pass_area_m2"], 100)
        self.assertEqual(result["proposed_repeater_pass_area_m2"], 70)
        self.assertEqual(result["overlap_area_m2"], 30)
        self.assertEqual(result["additional_area_m2"], 40)
        self.assertEqual(
            result["modelled_coverage_after_proposal"]["definite_pass_area_m2"],
            140,
        )

    def test_proposed_pass_over_unknown_and_unassessed_is_unresolved_gain(self):
        result = aggregate_coverage_gain(
            [
                self.cell("unknown", 12, "unknown", "pass"),
                self.cell("unassessed", 18, "unassessed", "pass"),
                self.cell("candidate-unknown", 10, "fail", "unknown"),
                self.cell("candidate-unassessed", 20, "fail", "unassessed"),
                self.cell("known-overlap", 5, "pass", "unknown"),
            ]
        )

        self.assertEqual(result["additional_area_m2"], 0)
        self.assertEqual(result["candidate_pass_existing_unknown_area_m2"], 12)
        self.assertEqual(
            result["candidate_pass_existing_unassessed_area_m2"], 18
        )
        self.assertEqual(result["existing_unknown_area_m2"], 12)
        self.assertEqual(result["existing_unassessed_area_m2"], 18)
        self.assertEqual(result["proposed_unknown_area_m2"], 15)
        self.assertEqual(result["proposed_unassessed_area_m2"], 20)
        after = result["modelled_coverage_after_proposal"]
        self.assertEqual(after["definite_pass_area_m2"], 35)
        self.assertEqual(after["definite_fail_area_m2"], 0)
        self.assertEqual(after["unresolved_area_m2"], 30)
        self.assertEqual(after["unresolved_with_unknown_state_area_m2"], 10)
        self.assertEqual(after["unresolved_with_unassessed_state_area_m2"], 20)

    def test_reports_all_joint_states_and_conserves_area(self):
        states = ("pass", "fail", "unknown", "unassessed")
        cells = [
            self.cell(f"{existing}-{proposed}", index + 1, existing, proposed)
            for index, (existing, proposed) in enumerate(
                itertools.product(states, repeat=2)
            )
        ]
        result = aggregate_coverage_gain(cells)

        self.assertEqual(len(result["joint_states"]), 16)
        self.assertEqual(
            [
                (entry["existing_state"], entry["proposed_state"])
                for entry in result["joint_states"]
            ],
            list(itertools.product(states, repeat=2)),
        )
        self.assertTrue(
            all(entry["cell_count"] == 1 for entry in result["joint_states"])
        )
        joint_area = math.fsum(entry["area_m2"] for entry in result["joint_states"])
        self.assertAlmostEqual(
            joint_area, result["total_assessed_domain_area_m2"], places=12
        )
        after = result["modelled_coverage_after_proposal"]
        self.assertAlmostEqual(
            math.fsum(
                after[key]
                for key in (
                    "definite_pass_area_m2",
                    "definite_fail_area_m2",
                    "unresolved_area_m2",
                )
            ),
            result["total_assessed_domain_area_m2"],
            places=12,
        )

    def test_candidate_with_no_gain_and_empty_input(self):
        no_gain = aggregate_coverage_gain(
            [
                self.cell("existing", 8, "pass", "fail"),
                self.cell("neither", 3, "fail", "fail"),
            ]
        )
        self.assertEqual(no_gain["additional_area_m2"], 0)
        self.assertEqual(no_gain["overlap_area_m2"], 0)
        self.assertEqual(
            no_gain["modelled_coverage_after_proposal"]["definite_pass_area_m2"],
            8,
        )

        empty = aggregate_coverage_gain([])
        self.assertEqual(empty["status"], "empty")
        self.assertEqual(empty["cell_count"], 0)
        self.assertEqual(empty["total_assessed_domain_area_m2"], 0)
        self.assertTrue(
            all(
                entry["cell_count"] == 0 and entry["area_m2"] == 0
                for entry in empty["joint_states"]
            )
        )
        self.assertEqual(
            empty["modelled_coverage_after_proposal"]["unresolved_area_m2"], 0
        )

    def test_results_are_order_independent_and_input_is_not_mutated(self):
        cells = [
            self.cell(["grid", 1], 0.1, "fail", "pass"),
            self.cell(["grid", 2], 0.2, "unknown", "unassessed"),
            self.cell(["grid", 3], 0.3, "pass", "pass"),
            self.cell(["grid", 4], 1e16, "fail", "fail"),
        ]
        original = copy.deepcopy(cells)
        forward = aggregate_coverage_gain(cells)
        reverse = aggregate_coverage_gain(list(reversed(cells)))

        self.assertEqual(forward, reverse)
        self.assertEqual(cells, original)
        self.assertFalse(
            forward["screening_states_are_confirmed_communication_outcomes"]
        )

    def test_rejects_duplicate_ids_including_equivalent_sequence_ids(self):
        with self.assertRaisesRegex(ValueError, "duplicate cell_id"):
            aggregate_coverage_gain(
                [
                    self.cell("duplicate", 1, "fail", "pass"),
                    self.cell("duplicate", 2, "fail", "pass"),
                ]
            )
        with self.assertRaisesRegex(ValueError, "duplicate cell_id"):
            aggregate_coverage_gain(
                [
                    self.cell(["grid", 1], 1, "fail", "pass"),
                    self.cell(("grid", 1), 2, "fail", "pass"),
                ]
            )

    def test_rejects_invalid_records_areas_states_and_ids(self):
        invalid_cells = [
            None,
            {},
            self.cell("", 1, "fail", "pass"),
            self.cell(True, 1, "fail", "pass"),
            self.cell("bad-area", 0, "fail", "pass"),
            self.cell("negative", -1, "fail", "pass"),
            self.cell("nan", math.nan, "fail", "pass"),
            self.cell("infinite", math.inf, "fail", "pass"),
            self.cell("boolean-area", True, "fail", "pass"),
            self.cell("text-area", "1", "fail", "pass"),
            self.cell("bad-existing", 1, "invalid", "pass"),
            self.cell("bad-proposed", 1, "fail", "blocked"),
        ]
        for cell in invalid_cells:
            with self.subTest(cell=cell):
                with self.assertRaises((TypeError, ValueError)):
                    aggregate_coverage_gain([cell])

        with self.assertRaises(TypeError):
            aggregate_coverage_gain("not cells")
        missing_fields = self.cell("missing-fields", 1, "fail", "pass")
        del missing_fields["area_m2"]
        with self.assertRaises(ValueError):
            aggregate_coverage_gain([missing_fields])

    def test_rejects_overflowing_aggregate_area(self):
        with self.assertRaisesRegex(ValueError, "finite numeric range"):
            aggregate_coverage_gain(
                [
                    self.cell("large-a", 1e308, "fail", "pass"),
                    self.cell("large-b", 1e308, "fail", "pass"),
                ]
            )

    def test_enforces_input_limit_and_aggregates_large_bounded_dataset(self):
        cells = [
            self.cell(index, 0.5, "fail", "pass")
            for index in range(20_000)
        ]
        result = aggregate_coverage_gain(cells)
        self.assertEqual(result["cell_count"], 20_000)
        self.assertEqual(result["additional_area_m2"], 10_000)

        with mock.patch("rf.coverage_gain.MAX_COVERAGE_GAIN_CELLS", 2):
            with self.assertRaisesRegex(ValueError, "item limit"):
                aggregate_coverage_gain(
                    self.cell(index, 1, "fail", "pass") for index in range(3)
                )

        self.assertEqual(MAX_COVERAGE_GAIN_CELLS, 100_000)


if __name__ == "__main__":
    unittest.main()
