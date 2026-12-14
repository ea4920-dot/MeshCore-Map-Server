import copy
import inspect
import math
import unittest
from collections import Counter
from unittest import mock

import rf.coverage_assessment as coverage_assessment
from rf.coverage_assessment import (
    MAX_ASSESSMENT_CELLS,
    MAX_PATH_EVALUATIONS,
    assess_geographical_coverage,
)
from rf.coverage_grid import generate_coverage_grid
from rf.rf_link_budget import RadioPathParameters


BOUNDARY = {"west": 0.0, "south": 0.0, "east": 0.005, "north": 0.005}


def radio_profile(power=20):
    return {
        "transmit_power_dbm": power,
        "transmit_antenna_gain_dbi": 2,
        "receive_antenna_gain_dbi": 2,
        "transmit_system_loss_db": 1,
        "receive_system_loss_db": 1,
        "receiver_sensitivity_dbm": -120,
    }


def repeater(repeater_id, coordinates, power=20):
    return {
        "repeater_id": repeater_id,
        "coordinates": coordinates,
        "antenna_height_m": 20,
        "radio_profile": radio_profile(power),
    }


class CoverageAssessmentTests(unittest.TestCase):
    def setUp(self):
        self.candidate = {
            "coordinates": (0.01, 0.01),
            "antenna_height_m": 20,
            "radio_profile": radio_profile(30),
        }
        self.existing = [
            repeater("r-a", (0.02, 0.02), 10),
            repeater("r-b", (0.03, 0.03), 11),
        ]
        self.receiver_profile = radio_profile(5)

    def arguments(self, **overrides):
        arguments = {
            "boundary": BOUNDARY,
            "cell_size_m": 1_000,
            "existing_repeaters": self.existing,
            "active_repeater_ids": ["r-a"],
            "proposed_repeater": self.candidate,
            "receiver_radio_profile": self.receiver_profile,
            "receiver_antenna_height_m": 5,
            "radio_frequency_mhz": 868,
            "fresnel_clearance_fraction": 0.6,
            "required_link_margin_db": 0,
            "direction": "bidirectional",
        }
        arguments.update(overrides)
        return arguments

    def run_with_states(self, responses, **overrides):
        existing_coordinates = {
            item["coordinates"] for item in self.existing
        }

        def fake_screen(**kwargs):
            first = kwargs["transmitter_coordinates"]
            second = kwargs["receiver_coordinates"]
            if first == self.candidate["coordinates"]:
                role = (
                    "candidate_backhaul"
                    if second in existing_coordinates
                    else "proposed_to_cell"
                )
            else:
                role = "existing_to_cell"
            value = responses[role]
            state = value(kwargs) if callable(value) else value
            return self.screening_result(state)

        with mock.patch.object(
            coverage_assessment, "screen_radio_path", side_effect=fake_screen
        ):
            return assess_geographical_coverage(**self.arguments(**overrides))

    @staticmethod
    def screening_result(state):
        reason = f"synthetic_{state}"
        return {
            "state": state,
            "failure_reasons": [reason] if state == "fail" else [],
            "unknown_reasons": [reason] if state == "unknown" else [],
            "unassessed_reasons": [reason] if state == "unassessed" else [],
            "terrain_failure_reason": (
                "dem_missing" if state == "unassessed" else None
            ),
        }

    @staticmethod
    def successful_terrain(**_kwargs):
        return {
            "geometric_los": True,
            "fresnel_status": "sufficient_fresnel_clearance",
            "minimum_fresnel_clearance_m": 5.0,
            "minimum_fresnel_clearance_ratio": 0.8,
            "terrain_failure_reason": None,
        }

    def default_responses(self, **overrides):
        responses = {
            "existing_to_cell": "fail",
            "proposed_to_cell": "pass",
            "candidate_backhaul": "pass",
        }
        responses.update(overrides)
        return responses

    def test_explicit_empty_active_scenario_is_distinct_and_has_no_backhaul(self):
        result = self.run_with_states(
            self.default_responses(),
            active_repeater_ids=[],
        )

        self.assertEqual(result["existing_scenario_pass_area_m2"], 0)
        self.assertEqual(
            result["definite_modelled_additional_local_area_m2"],
            result["total_assessment_area_m2"],
        )
        self.assertEqual(result["candidate_backhaul"]["state"], "fail")
        self.assertEqual(
            result["conditional_network_connected_additional_area_m2"], 0
        )
        self.assertEqual(result["network_connected_gain_status"], "not_connected")

    def test_unsupplied_active_scenario_remains_unknown_and_gain_unresolved(self):
        result = self.run_with_states(
            self.default_responses(),
            existing_repeaters=[],
            active_repeater_ids=None,
        )

        self.assertEqual(
            result["existing_unknown_area_m2"], result["total_assessment_area_m2"]
        )
        self.assertEqual(result["candidate_backhaul"]["state"], "unknown")
        self.assertEqual(
            result["unresolved_candidate_pass_area_m2"],
            result["total_assessment_area_m2"],
        )
        self.assertIsNone(
            result["conditional_network_connected_additional_area_m2"]
        )
        self.assertEqual(result["network_connected_gain_status"], "unresolved")

    def test_terrain_work_diagnostics_report_budget_without_inventing_usage(self):
        from rf.coverage_screening import create_terrain_work_budget

        budget = create_terrain_work_budget(maximum=100)
        result = self.run_with_states(
            self.default_responses(), active_repeater_ids=[], budget=budget
        )
        self.assertEqual(result["terrain_work_units_consumed"], 0)
        self.assertEqual(result["terrain_work_units_remaining"], 100)

    def test_one_selected_existing_repeater_is_evaluated(self):
        result = self.run_with_states(
            self.default_responses(existing_to_cell="pass", proposed_to_cell="fail"),
        )

        self.assertEqual(
            result["existing_scenario_pass_area_m2"],
            result["total_assessment_area_m2"],
        )
        self.assertEqual(result["definite_modelled_additional_local_area_m2"], 0)
        self.assertEqual(
            result["path_evaluations_by_role"]["existing_to_cell"],
            result["cell_count"],
        )

    def test_request_scoped_baseline_cache_reuses_only_matching_scenarios(self):
        calls = Counter()

        def fake_screen(**kwargs):
            first = kwargs["transmitter_coordinates"]
            second = kwargs["receiver_coordinates"]
            if first == self.candidate["coordinates"]:
                role = (
                    "candidate_backhaul"
                    if second in {item["coordinates"] for item in self.existing}
                    else "proposed_to_cell"
                )
            else:
                role = "existing_to_cell"
            calls[role] += 1
            return self.screening_result("pass")

        cache = {}
        with mock.patch.object(
            coverage_assessment, "screen_radio_path", side_effect=fake_screen
        ):
            first = assess_geographical_coverage(
                **self.arguments(),
                existing_state_cache=cache,
            )
            first_existing_calls = calls["existing_to_cell"]
            second = assess_geographical_coverage(
                **self.arguments(),
                existing_state_cache=cache,
            )

            changed_existing = copy.deepcopy(self.existing)
            changed_existing[0]["radio_profile"]["transmit_power_dbm"] += 1
            third = assess_geographical_coverage(
                **self.arguments(existing_repeaters=changed_existing),
                existing_state_cache=cache,
            )

        self.assertEqual(first_existing_calls, first["cell_count"])
        self.assertEqual(second["existing_state_cache_hits"], second["cell_count"])
        self.assertNotIn("existing_to_cell", second["path_evaluations_by_role"])
        self.assertEqual(
            second["path_evaluations"],
            second["cell_count"] + second["candidate_backhaul"]["screened_target_count"],
        )
        self.assertEqual(third["existing_state_cache_hits"], 0)
        self.assertEqual(
            third["path_evaluations_by_role"]["existing_to_cell"],
            third["cell_count"],
        )
        for result in (first, second, third):
            self.assertEqual(
                [cell["existing_state"] for cell in result["cells"]],
                ["pass"] * result["cell_count"],
            )

    def test_multiple_repeaters_preserve_any_pass_and_stop_after_success(self):
        def baseline_state(kwargs):
            power = kwargs["transmitter_radio_profile"]["transmit_power_dbm"]
            return "fail" if power == 10 else "pass"

        result = self.run_with_states(
            self.default_responses(
                existing_to_cell=baseline_state,
                proposed_to_cell="fail",
            ),
            active_repeater_ids=["r-b", "r-a"],
        )

        self.assertEqual(
            result["existing_scenario_pass_area_m2"],
            result["total_assessment_area_m2"],
        )
        self.assertEqual(
            result["path_evaluations_by_role"]["existing_to_cell"],
            result["cell_count"] * 2,
        )
        self.assertEqual(result["definite_modelled_additional_local_area_m2"], 0)

    def test_candidate_adds_local_and_network_connected_coverage_when_backhaul_passes(self):
        result = self.run_with_states(self.default_responses())

        self.assertEqual(
            result["definite_modelled_additional_local_area_m2"],
            result["total_assessment_area_m2"],
        )
        self.assertEqual(
            result["conditional_network_connected_additional_area_m2"],
            result["total_assessment_area_m2"],
        )
        self.assertEqual(result["candidate_backhaul"]["state"], "pass")
        self.assertEqual(
            result["network_connected_gain_status"], "conditional"
        )

    def test_candidate_with_no_local_gain_does_not_inflate_coverage(self):
        result = self.run_with_states(
            self.default_responses(
                existing_to_cell="pass",
                proposed_to_cell="fail",
            )
        )

        self.assertEqual(result["definite_modelled_additional_local_area_m2"], 0)
        self.assertEqual(result["existing_proposed_overlap_area_m2"], 0)
        self.assertEqual(
            result["conditional_network_connected_additional_area_m2"], 0
        )

    def test_blocked_backhaul_keeps_local_footprint_separate(self):
        result = self.run_with_states(
            self.default_responses(candidate_backhaul="fail")
        )

        self.assertEqual(
            result["definite_modelled_additional_local_area_m2"],
            result["total_assessment_area_m2"],
        )
        self.assertEqual(result["candidate_backhaul"]["state"], "fail")
        self.assertEqual(
            result["conditional_network_connected_additional_area_m2"], 0
        )
        self.assertEqual(
            result["network_connected_coverage"]["modelled_coverage_after_proposal"][
                "definite_pass_area_m2"
            ],
            0,
        )

    def test_unknown_backhaul_reports_unresolved_connected_gain(self):
        result = self.run_with_states(
            self.default_responses(candidate_backhaul="unknown")
        )

        self.assertEqual(
            result["candidate_backhaul"]["state"], "unknown"
        )
        self.assertIsNone(
            result["conditional_network_connected_additional_area_m2"]
        )
        self.assertEqual(
            result["network_connected_unresolved_candidate_area_m2"],
            result["total_assessment_area_m2"],
        )

    def test_unassessed_backhaul_keeps_local_coverage_and_reports_unresolved_gain(self):
        cell_count = generate_coverage_grid(BOUNDARY, 1_000)["cell_count"]
        result = self.run_with_states(
            self.default_responses(candidate_backhaul="pass"),
            max_path_evaluations=cell_count * 2,
        )

        self.assertEqual(
            result["path_evaluations_by_role"]["existing_to_cell"],
            cell_count,
        )
        self.assertEqual(
            result["path_evaluations_by_role"]["proposed_to_cell"],
            cell_count,
        )
        self.assertEqual(result["candidate_backhaul"]["state"], "unassessed")
        self.assertEqual(
            result["conditional_network_connected_additional_area_m2"], None
        )
        self.assertEqual(
            result["network_connected_unresolved_candidate_area_m2"],
            result["total_assessment_area_m2"],
        )

    def test_unknown_or_unassessed_existing_paths_are_not_converted_to_fail(self):
        for state in ("unknown", "unassessed"):
            with self.subTest(state=state):
                result = self.run_with_states(
                    self.default_responses(
                        existing_to_cell=state,
                        proposed_to_cell="pass",
                    )
                )
                expected_key = (
                    "existing_unknown_area_m2"
                    if state == "unknown"
                    else "existing_unassessed_area_m2"
                )
                self.assertEqual(
                    result[expected_key], result["total_assessment_area_m2"]
                )
                self.assertEqual(
                    result["definite_modelled_additional_local_area_m2"], 0
                )
                self.assertEqual(
                    result["unresolved_candidate_pass_area_m2"],
                    result["total_assessment_area_m2"],
                )

    def test_existing_fail_plus_unresolved_repeater_is_not_a_known_network_fail(self):
        for unresolved_state, expected_area_key in (
            ("unknown", "existing_unknown_area_m2"),
            ("unassessed", "existing_unassessed_area_m2"),
        ):
            with self.subTest(unresolved_state=unresolved_state):
                def baseline_state(kwargs):
                    power = kwargs["transmitter_radio_profile"]["transmit_power_dbm"]
                    return "fail" if power == 10 else unresolved_state

                result = self.run_with_states(
                    self.default_responses(
                        existing_to_cell=baseline_state,
                        proposed_to_cell="pass",
                    ),
                    active_repeater_ids=["r-a", "r-b"],
                )
                self.assertEqual(
                    result[expected_area_key],
                    result["total_assessment_area_m2"],
                )
                self.assertEqual(
                    result["definite_modelled_additional_local_area_m2"], 0
                )

    def test_missing_radio_profiles_remain_unknown(self):
        result = assess_geographical_coverage(
            **self.arguments(
                active_repeater_ids=[],
                existing_repeaters=[],
                proposed_repeater={
                    "coordinates": self.candidate["coordinates"],
                    "antenna_height_m": 20,
                },
                receiver_radio_profile=None,
                terrain_evaluator=self.successful_terrain,
            )
        )

        self.assertEqual(
            result["proposed_local_unknown_area_m2"],
            result["total_assessment_area_m2"],
        )
        self.assertEqual(result["definite_modelled_additional_local_area_m2"], 0)

    def test_missing_dem_is_unassessed_not_failed(self):
        result = assess_geographical_coverage(
            **self.arguments(
                active_repeater_ids=[],
                existing_repeaters=[],
                datasets=[],
            )
        )

        self.assertEqual(
            result["proposed_local_unassessed_area_m2"],
            result["total_assessment_area_m2"],
        )
        self.assertEqual(result["definite_modelled_additional_local_area_m2"], 0)
        self.assertGreater(
            result["per_reason_diagnostic_counts"]["screening"]["unassessed"].get(
                "dem_missing", 0
            ),
            0,
        )

    def test_terrain_budget_exhaustion_preserves_area_and_marks_remaining_unassessed(self):
        from rf.coverage_screening import create_terrain_work_budget

        result = self.run_with_states(
            self.default_responses(),
            active_repeater_ids=[],
            budget=create_terrain_work_budget(maximum=0),
        )

        self.assertEqual(
            result["computation_limits"]["status"],
            "terrain_work_budget_exhausted",
        )
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["path_evaluations"], 0)
        self.assertEqual(result["existing_unassessed_area_m2"], 0)
        self.assertEqual(
            result["proposed_local_unassessed_area_m2"],
            result["total_assessment_area_m2"],
        )
        self.assertAlmostEqual(
            math.fsum(cell["area_m2"] for cell in result["cells"]),
            result["total_assessment_area_m2"],
        )

    def test_deadline_exhaustion_preserves_cell_area_and_known_empty_baseline(self):
        result = self.run_with_states(
            self.default_responses(),
            active_repeater_ids=[],
            deadline=0,
        )

        self.assertEqual(
            result["computation_limits"]["status"], "deadline_exhausted"
        )
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["path_evaluations"], 0)
        self.assertEqual(
            result["local_coverage"]["existing_modelled_pass_area_m2"], 0
        )
        self.assertTrue(
            all(cell["existing_state"] == "fail" for cell in result["cells"])
        )
        self.assertTrue(
            all(cell["proposed_local_state"] == "unassessed" for cell in result["cells"])
        )

    def test_cell_sizes_conserve_the_same_boundary_area(self):
        fine = self.run_with_states(
            self.default_responses(),
            active_repeater_ids=[],
            cell_size_m=100,
        )
        coarse = self.run_with_states(
            self.default_responses(),
            active_repeater_ids=[],
            cell_size_m=1_500,
        )

        self.assertNotEqual(fine["cell_count"], coarse["cell_count"])
        self.assertAlmostEqual(
            fine["total_assessment_area_m2"],
            coarse["total_assessment_area_m2"],
            delta=fine["grid"]["area_conservation_tolerance_m2"],
        )
        for result in (fine, coarse):
            self.assertAlmostEqual(
                math.fsum(cell["area_m2"] for cell in result["cells"]),
                result["grid_boundary_area_m2"],
                delta=result["grid"]["area_conservation_tolerance_m2"],
            )

    def test_input_order_does_not_change_results_or_mutate_inputs(self):
        records = copy.deepcopy(self.existing)
        ids = ["r-a", "r-b"]
        original_records = copy.deepcopy(records)
        first = self.run_with_states(
            self.default_responses(
                existing_to_cell=lambda kwargs: (
                    "pass"
                    if kwargs["transmitter_radio_profile"]["transmit_power_dbm"]
                    == 10
                    else "fail"
                )
            ),
            existing_repeaters=records,
            active_repeater_ids=ids,
        )
        second = self.run_with_states(
            self.default_responses(
                existing_to_cell=lambda kwargs: (
                    "pass"
                    if kwargs["transmitter_radio_profile"]["transmit_power_dbm"]
                    == 10
                    else "fail"
                )
            ),
            existing_repeaters=list(reversed(records)),
            active_repeater_ids=list(reversed(ids)),
        )

        self.assertEqual(first, second)
        self.assertEqual(records, original_records)

    def test_path_and_cell_limits_are_explicit_and_never_drop_area(self):
        limited = self.run_with_states(
            self.default_responses(),
            active_repeater_ids=[],
            max_path_evaluations=2,
        )

        self.assertEqual(
            limited["computation_limits"]["status"], "path_evaluation_limit"
        )
        self.assertEqual(limited["status"], "partial")
        self.assertEqual(limited["path_evaluations"], 2)
        self.assertEqual(limited["cell_count"], len(limited["cells"]))
        self.assertAlmostEqual(
            math.fsum(cell["area_m2"] for cell in limited["cells"]),
            limited["total_assessment_area_m2"],
        )
        self.assertTrue(
            any(cell["proposed_local_state"] == "unassessed" for cell in limited["cells"])
        )
        with self.assertRaisesRegex(ValueError, "generated grid exceeds the 1-cell limit"):
            assess_geographical_coverage(
                **self.arguments(max_cells=1)
            )
        with self.assertRaisesRegex(ValueError, "max_path_evaluations"):
            self.run_with_states(
                self.default_responses(),
                max_path_evaluations=MAX_PATH_EVALUATIONS + 1,
            )
        with self.assertRaisesRegex(ValueError, "at least the supplied DEM resolution"):
            self.run_with_states(
                self.default_responses(),
                cell_size_m=100,
                dem_resolution_m=200,
            )
        self.assertEqual(MAX_ASSESSMENT_CELLS, 1_000)

    def test_real_screening_composes_with_grid_and_aggregator(self):
        profile = RadioPathParameters(30, 2, 2, 1, 1, -120)
        result = assess_geographical_coverage(
            **self.arguments(
                active_repeater_ids=[],
                existing_repeaters=[],
                proposed_repeater={
                    **self.candidate,
                    "radio_profile": profile,
                },
                receiver_radio_profile=profile,
                terrain_evaluator=self.successful_terrain,
            )
        )

        self.assertEqual(result["proposed_local_pass_area_m2"], result["total_assessment_area_m2"])
        self.assertEqual(
            result["definite_modelled_additional_local_area_m2"],
            result["total_assessment_area_m2"],
        )
        self.assertFalse(result["confirmed_coverage_or_ack_probability"])
        self.assertTrue(
            all(cell["proposed_local_state"] == "pass" for cell in result["cells"])
        )

    def test_assessment_is_independent_of_repeater_planner_scoring(self):
        source = inspect.getsource(coverage_assessment)
        self.assertNotIn("score_candidate", source)
        self.assertNotIn("planning.repeater_planner", source)

    def test_rejects_malformed_repeater_scenarios(self):
        with self.assertRaisesRegex(ValueError, "missing directory entries"):
            assess_geographical_coverage(
                **self.arguments(active_repeater_ids=["missing"])
            )
        with self.assertRaisesRegex(ValueError, "duplicate repeater_id"):
            assess_geographical_coverage(
                **self.arguments(
                    existing_repeaters=[self.existing[0], self.existing[0]]
                )
            )
        with self.assertRaises((TypeError, ValueError)):
            assess_geographical_coverage(
                **self.arguments(
                    proposed_repeater={
                        "coordinates": (math.nan, 0),
                        "antenna_height_m": 10,
                    }
                )
            )


if __name__ == "__main__":
    unittest.main()

class SpatialBudgetFairnessTests(unittest.TestCase):
    def test_balanced_order_spreads_early_work_across_grid(self):
        from rf.coverage_assessment import _spatially_balanced_cell_order

        cells = [
            {"grid_row": row, "grid_column": col}
            for row in range(16) for col in range(16)
        ]
        order = _spatially_balanced_cell_order(cells)
        self.assertEqual(sorted(order), list(range(256)))
        early = [cells[index] for index in order[:32]]
        quadrants = {
            (cell["grid_row"] // 8, cell["grid_column"] // 8)
            for cell in early
        }
        self.assertEqual(len(quadrants), 4)
        self.assertEqual(order, _spatially_balanced_cell_order(cells))

    def test_balanced_order_preserves_grid_cell_result_order(self):
        from rf.coverage_assessment import _spatially_balanced_cell_order

        cells = [
            {"grid_row": row, "grid_column": col}
            for row in range(8) for col in range(8)
        ]
        visited = _spatially_balanced_cell_order(cells)
        results = [None] * len(cells)
        for index in visited:
            results[index] = (cells[index]["grid_row"], cells[index]["grid_column"])
        self.assertEqual(results, [(r, c) for r in range(8) for c in range(8)])
