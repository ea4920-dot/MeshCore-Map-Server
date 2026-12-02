import math
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from rasterio.io import MemoryFile
from rasterio.transform import from_origin
from rasterio.warp import transform_bounds

_initial_data = tempfile.TemporaryDirectory(prefix="meshcore-planner-import-")
os.environ["DATA_DIR"] = _initial_data.name

import app as server
import repeater_planner as planner
from location_lab import distance_km


KEY = "aa" + "11" * 31
KEY_B = "bb2233" + "44" * 29
KEY_C = "778899" + "55" * 29
KEY_D = "99aabb" + "66" * 29
KEY_A_SHADOW = "aa11ff" + "77" * 29
ETA1_BASE = "828f55" + "11" * 29
OTHER_82 = "82" + "22" * 31
AREA = {"south": 37.45, "west": -122.30, "north": 37.55, "east": -122.10}
PLAN = {
    "area": AREA,
    "candidate_height_m": 12,
    "existing_height_m": 10,
    "max_radius_km": 15,
    "recommendation_count": 5,
    "grid_size": 9,
}


def route_packet(hops, width=3, route_type=1, payload=b"\x00"):
    header = bytes([route_type]) + (
        b"\x11\x22\x33\x44" if route_type in (0, 3) else b""
    )
    path_length = ((width - 1) << 6) | len(hops)
    return (
        header
        + bytes([path_length])
        + b"".join(bytes.fromhex(value) for value in hops)
        + payload
    ).hex()


def packet_observation(payload_hex, **overrides):
    row = {
        "id": 1,
        "kind": "packet",
        "session_id": "survey-a",
        "ts": "2026-01-02T03:04:05Z",
        "lat": 37.5,
        "lon": -122.2,
        "rssi": -90,
        "snr": 4,
        "node_id": "receiver-a",
        "payload_hex": payload_hex,
    }
    row.update(overrides)
    return row


def make_rows(sessions=("survey-a", "survey-b", "survey-c"), packets=True):
    rows = []
    for session_index, session in enumerate(sessions):
        for index in range(12):
            lat = 37.46 + index * 0.007
            lon = -122.28 + session_index * 0.025
            ts = f"2026-01-01T00:{index:02d}:00+00:00"
            rows.append({
                "kind": "track", "ts": ts, "lat": lat, "lon": lon,
                "rssi": None, "snr": None, "payload_hex": None, "node_id": None,
                "session_id": session,
            })
            if packets and index in (2, 6, 10):
                rows.append({
                    "kind": "packet", "ts": ts + f".{session_index}", "lat": lat, "lon": lon,
                    "rssi": -118 if index in (6, 10) else -90, "snr": -8 if index in (6, 10) else 4,
                    "payload_hex": "000000000001aa", "node_id": f"node-{session_index}",
                    "session_id": session,
                })
    return rows


def directory(lat=37.50, lon=-122.29):
    return [{
        "public_key": KEY, "name": "Existing relay", "lat": lat, "lon": lon,
    }]


def los_analysis(visible, failure_reason=None):
    if visible is True:
        status = "sufficient_fresnel_clearance"
    elif visible is False:
        status = "geometric_los_blocked"
    elif failure_reason in (
        "work_budget_exhausted",
        "sample_limit_exhausted",
        "deadline_exhausted",
    ):
        status = "unassessed"
    else:
        status = "terrain_unavailable"
    return {
        "geometric_los": visible,
        "fresnel_status": status,
        "minimum_fresnel_clearance_m": None,
        "minimum_fresnel_clearance_ratio": None,
        "terrain_failure_reason": failure_reason,
    }


def rf_configuration(public_keys=(KEY,), **overrides):
    endpoint = {
        "transmit_power_dbm": 20,
        "antenna_gain_dbi": 2,
        "system_loss_db": 1,
        "receiver_sensitivity_dbm": -110,
    }
    repeater = {
        "transmit_power_dbm": 14,
        "antenna_gain_dbi": 5,
        "system_loss_db": 3,
        "receiver_sensitivity_dbm": -105,
    }
    configuration = {
        "frequency_mhz": 915,
        "candidate": dict(endpoint),
        "existing_repeaters": {
            public_key: dict(repeater) for public_key in public_keys
        },
    }
    configuration.update(overrides)
    return configuration


class RepeaterPlannerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="meshcore-planner-test-")
        server.DB = Path(self.temp.name) / "wardriver.sqlite"
        server.init()
        self.client = server.app.test_client()

    def tearDown(self):
        self.temp.cleanup()

    def assess_one_candidate_terrain(
        self,
        repeaters,
        outcomes,
        targets=(),
        *,
        request_document=PLAN,
        deadline=None,
        work_budget=None,
    ):
        request = planner.validate_plan_request(request_document)
        candidate = planner._base_candidate_score(
            {"lat": 37.5, "lon": -122.2},
            [],
            [],
            repeaters,
            request,
            50,
        )
        candidate["_base_rank"] = candidate["score"]
        results = iter(outcomes)

        class FakeDataset:
            pass

        def fake_los(*_args, budget, **_kwargs):
            visible, reason = next(results)
            if visible is None:
                if reason in (
                    "work_budget_exhausted",
                    "sample_limit_exhausted",
                    "deadline_exhausted",
                ):
                    budget.mark_unassessed(reason)
                else:
                    budget.mark_unavailable(reason)
            return los_analysis(visible, reason)

        with mock.patch("repeater_planner._sample_elevation", return_value=100.0), mock.patch(
            "repeater_planner._los_analysis", side_effect=fake_los
        ):
            planner._assess_terrain(
                [candidate],
                list(targets),
                repeaters,
                request,
                [FakeDataset()],
                planner.time.monotonic() + 60 if deadline is None else deadline,
                work_budget or planner._TerrainWorkBudget(),
            )
        return candidate

    def test_candidate_grid_and_weak_area_access_are_bounded_and_reproducible(self):
        rows = make_rows()
        request = planner.validate_plan_request(PLAN)
        first = planner.plan_repeater_sites(rows, directory(), request)
        second = planner.plan_repeater_sites(rows, directory(), request)
        self.assertEqual(first, second)
        self.assertEqual(first["settings"]["candidate_count_evaluated"], 81)
        self.assertGreater(first["survey"]["weak_reception_cells"], 0)
        self.assertGreater(first["survey"]["surveyed_uncertain_cells"], 0)
        self.assertGreaterEqual(len(first["candidates"]), 3)
        for candidate in first["candidates"]:
            self.assertTrue(AREA["south"] <= candidate["lat"] <= AREA["north"])
            self.assertTrue(AREA["west"] <= candidate["lon"] <= AREA["east"])
            self.assertGreater(candidate["score_breakdown"]["surveyed_weak_or_uncertain_area_access"], 0)
            self.assertIn("not a probability", candidate["score_type"])

    def test_valley_scenario_ranks_candidate_near_repeated_weak_survey_cells(self):
        area = {"south": 37.47, "west": -122.23, "north": 37.53, "east": -122.17}
        rows = []
        for session in ("valley-a", "valley-b", "valley-c"):
            for index in range(-5, 6):
                lat = 37.5 + index * 0.0015
                lon = -122.2 + index * 0.0015
                ts = f"2026-02-01T00:{index + 10:02d}:00+00:00"
                rows.append({
                    "kind": "track", "ts": ts, "lat": lat, "lon": lon,
                    "rssi": None, "snr": None, "payload_hex": None, "node_id": None,
                    "session_id": session,
                })
                rows.append({
                    "kind": "packet", "ts": ts + ".1", "lat": lat, "lon": lon,
                    "rssi": -119, "snr": -9, "payload_hex": "000000000001aa",
                    "node_id": session, "session_id": session,
                })
        request = planner.validate_plan_request({
            **PLAN, "area": area, "max_radius_km": 1.5, "grid_size": 11,
        })
        result = planner.plan_repeater_sites(rows, [], request)
        closest_ranked = result["candidates"][0]
        self.assertLess(distance_km(closest_ranked["lat"], closest_ranked["lon"], 37.5, -122.2), 1.5)
        self.assertGreater(result["survey"]["weak_reception_cells"], 3)

    def test_ridge_terrain_exposes_sampled_line_of_sight_without_claiming_radio_coverage(self):
        class FakeDataset:
            crs = "EPSG:4326"
            transform = from_origin(-180, 90, 1, 1)
            width = 360
            height = 180

            def close(self):
                pass

        with mock.patch(
            "repeater_planner._open_dem",
            return_value=([FakeDataset()], "Terrain analysis performed", None),
        ), mock.patch("repeater_planner._sample_elevation", return_value=100.0):
            with mock.patch(
                "repeater_planner._sample_path_elevations",
                side_effect=lambda _datasets, points, **_kwargs: [100.0] * len(points),
            ):
                result = planner.plan_repeater_sites(
                    make_rows(), directory(), planner.validate_plan_request(PLAN), dem_dir="/fake-dem"
                )
        self.assertEqual(result["terrain_status"], "Terrain analysis partial")
        self.assertGreater(result["terrain_coverage"]["candidate_paths_checked"], 0)
        self.assertIn("capped at 40", result["terrain_warning"])
        self.assertIn("do not establish radio connectivity", result["coverage_footprint_status"])
        self.assertTrue(result["candidates"])
        self.assertTrue(result["candidates"][0]["terrain_assessed"])
        self.assertGreaterEqual(len(result["candidates"][0]["terrain_visibility_targets"]), 2)

    def test_synthetic_ridge_has_line_of_sight_to_two_valley_targets(self):
        class FakeDataset:
            crs = "EPSG:4326"
            transform = from_origin(-180, 90, 1, 1)
            width = 360
            height = 180

        ridge = (37.5, -122.2)

        def ridge_elevations(_datasets, points):
            return [250.0 if point == ridge else 0.0 for point in points]

        with mock.patch(
            "repeater_planner._sample_path_elevations",
            side_effect=lambda _datasets, points, **_kwargs: ridge_elevations(_datasets, points),
        ):
            west_valley = planner._los([FakeDataset()], ridge, (37.5, -122.22), 12, 2)
            east_valley = planner._los([FakeDataset()], ridge, (37.5, -122.18), 12, 2)
        self.assertTrue(west_valley)
        self.assertTrue(east_valley)

    def test_terrain_line_of_sight_accounts_for_earth_curvature(self):
        class FakeDataset:
            crs = "EPSG:4326"
            transform = from_origin(-1, 1, 0.01, 0.01)
            width = 200
            height = 200

        with mock.patch(
            "repeater_planner._sample_path_elevations",
            side_effect=lambda _datasets, points, **_kwargs: [0.0] * len(points),
        ):
            long_path = planner._los([FakeDataset()], (0, 0), (0.7, 0), 10, 10)
            short_path = planner._los([FakeDataset()], (0, 0), (0.005, 0), 10, 10)
        self.assertFalse(long_path)
        self.assertTrue(short_path)

    def test_farther_clear_backhaul_survives_nearer_blocked_repeater(self):
        repeaters = [
            {"name": "Nearest", "lat": 37.5, "lon": -122.201},
            {"name": "Farther", "lat": 37.5, "lon": -122.21},
        ]
        candidate = self.assess_one_candidate_terrain(
            repeaters, [(False, None), (True, None)]
        )
        self.assertEqual(candidate["backhaul_terrain_status"], "terrain_clear")
        self.assertTrue(candidate["backhaul_terrain_visible"])
        self.assertEqual(candidate["backhaul_terrain_path_counts"]["blocked"], 1)
        self.assertEqual(candidate["backhaul_terrain_path_counts"]["clear"], 1)
        self.assertGreater(candidate["score_breakdown"]["geographic_backhaul_potential"], 0)

    def test_all_assessed_backhaul_paths_blocked_remains_blocked(self):
        repeaters = [
            {"name": "Relay A", "lat": 37.5, "lon": -122.201},
            {"name": "Relay B", "lat": 37.5, "lon": -122.21},
        ]
        candidate = self.assess_one_candidate_terrain(
            repeaters, [(False, None), (False, None)]
        )
        self.assertEqual(candidate["backhaul_terrain_status"], "terrain_blocked")
        self.assertFalse(candidate["backhaul_terrain_visible"])
        self.assertEqual(candidate["score_breakdown"]["geographic_backhaul_potential"], 0)

    def test_blocked_and_unassessed_backhaul_paths_remain_unknown(self):
        repeaters = [
            {"name": "Blocked", "lat": 37.5, "lon": -122.201},
            {"name": "Unassessed", "lat": 37.5, "lon": -122.21},
        ]
        candidate = self.assess_one_candidate_terrain(
            repeaters, [(False, None), (None, "work_budget_exhausted")]
        )
        self.assertEqual(candidate["backhaul_terrain_status"], "unassessed")
        self.assertIsNone(candidate["backhaul_terrain_visible"])
        self.assertFalse(candidate["backhaul_terrain_assessed"])
        self.assertGreater(candidate["score_breakdown"]["geographic_backhaul_potential"], 0)
        self.assertTrue(any("work budget" in warning for warning in candidate["warnings"]))

    def test_all_unassessed_backhaul_paths_do_not_claim_availability(self):
        repeaters = [
            {"name": "Relay A", "lat": 37.5, "lon": -122.201},
            {"name": "Relay B", "lat": 37.5, "lon": -122.21},
        ]
        candidate = self.assess_one_candidate_terrain(
            repeaters,
            [(None, "deadline_exhausted"), (None, "work_budget_exhausted")],
        )
        self.assertEqual(candidate["backhaul_terrain_status"], "unassessed")
        self.assertIsNone(candidate["backhaul_terrain_visible"])
        self.assertFalse(candidate["backhaul_terrain_assessed"])

    def test_partial_target_visibility_score_is_discounted_by_assessed_weight(self):
        targets = [
            {"lat": 37.5, "lon": -122.201, "category": "weak", "weight": 1.0},
            {"lat": 37.5, "lon": -122.21, "category": "weak", "weight": 1.0},
        ]
        candidate = self.assess_one_candidate_terrain(
            [],
            [(True, None), (None, "nodata")],
            targets,
        )
        self.assertEqual(candidate["score_breakdown"]["terrain_visibility"], 50)
        self.assertEqual(candidate["terrain_visibility_assessed_weight_fraction"], 0.5)
        self.assertEqual(candidate["terrain_target_path_counts"]["nodata"], 1)
        self.assertEqual(candidate["terrain_target_path_counts"]["clear"], 1)

    def test_missing_elevation_is_distinguished_from_nodata_and_budget_limits(self):
        repeaters = [{"name": "Relay", "lat": 37.5, "lon": -122.201}]
        nodata_candidate = self.assess_one_candidate_terrain(
            repeaters, [(None, "nodata")]
        )
        budget_candidate = self.assess_one_candidate_terrain(
            repeaters, [(None, "work_budget_exhausted")]
        )
        self.assertEqual(nodata_candidate["backhaul_terrain_status"], "terrain_unavailable")
        self.assertEqual(nodata_candidate["backhaul_terrain_path_counts"]["nodata"], 1)
        self.assertEqual(budget_candidate["backhaul_terrain_status"], "unassessed")
        self.assertEqual(
            budget_candidate["backhaul_terrain_path_counts"]["work_budget_exhausted"], 1
        )

    def test_deadline_in_terrain_phase_returns_reasoned_unassessed_paths(self):
        repeaters = [{"name": "Relay", "lat": 37.5, "lon": -122.201}]
        targets = [
            {"lat": 37.5, "lon": -122.202, "category": "weak", "weight": 1.0},
        ]
        candidate = self.assess_one_candidate_terrain(
            repeaters,
            [],
            targets,
            deadline=0,
        )
        self.assertFalse(candidate["terrain_assessed"])
        self.assertEqual(
            candidate["terrain_target_path_counts"]["deadline_exhausted"], 1
        )
        self.assertEqual(
            candidate["backhaul_terrain_path_counts"]["deadline_exhausted"], 1
        )
        self.assertEqual(candidate["backhaul_terrain_status"], "unassessed")
        self.assertTrue(any("planner deadline" in warning for warning in candidate["warnings"]))

    def test_no_geographic_backhaul_is_flagged_even_with_weak_area_targets(self):
        result = planner.plan_repeater_sites(
            make_rows(), [], planner.validate_plan_request(PLAN)
        )
        self.assertTrue(result["candidates"])
        self.assertFalse(result["candidates"][0]["geographic_backhaul_available"])
        self.assertEqual(result["candidates"][0]["score_breakdown"]["geographic_backhaul_potential"], 0)
        self.assertGreater(result["candidates"][0]["score_breakdown"]["surveyed_weak_or_uncertain_area_access"], 0)
        self.assertTrue(any("No known repeater" in warning for warning in result["candidates"][0]["warnings"]))

    def test_unsurveyed_area_is_not_fabricated_as_a_dead_zone(self):
        rows = [row for row in make_rows(packets=True) if row["kind"] == "packet"]
        result = planner.plan_repeater_sites(rows, directory(), planner.validate_plan_request(PLAN))
        self.assertEqual(result["uncertain_survey_targets"], [])
        self.assertEqual(result["survey"]["track_sessions"], 0)
        self.assertIn("not proof of a dead zone", result["evidence_note"])

    def test_sparse_packets_invalid_gps_and_invalid_rssi_are_reported(self):
        rows = make_rows(packets=False)
        rows.extend([
            {
                "kind": "packet", "ts": "one-packet", "lat": 37.50, "lon": -122.20,
                "rssi": -95, "snr": None, "payload_hex": "000000000001aa",
                "node_id": "node-one", "session_id": "survey-a",
            },
            {
                "kind": "packet", "ts": "bad-gps", "lat": 91, "lon": -122.2,
                "rssi": -90, "snr": 1, "payload_hex": "", "node_id": None,
                "session_id": "survey-a",
            },
            {
                "kind": "packet", "ts": "bad-rssi", "lat": 37.5, "lon": -122.2,
                "rssi": None, "snr": 1, "payload_hex": "", "node_id": None,
                "session_id": "survey-a",
            },
        ])
        result = planner.plan_repeater_sites(rows, directory(), planner.validate_plan_request(PLAN))
        self.assertEqual(result["survey"]["packet_reception_count"], 1)
        self.assertEqual(result["evidence_diagnostics"]["invalid_gps"], 1)
        self.assertEqual(result["evidence_diagnostics"]["invalid_rssi"], 1)
        self.assertGreater(result["survey"]["surveyed_uncertain_cells"], 0)

    def test_missing_dem_falls_back_to_geographic_only_scores(self):
        with mock.patch(
            "repeater_planner._open_dem",
            return_value=([], "Terrain unavailable", "No DEM_DATA_DIR is configured"),
        ):
            result = planner.plan_repeater_sites(
                make_rows(), directory(), planner.validate_plan_request(PLAN), dem_dir=None
            )
        self.assertEqual(result["terrain_status"], "Terrain unavailable")
        self.assertIn("preliminary geographic", result["coverage_footprint_status"])
        self.assertIsNone(result["candidates"][0]["score_breakdown"]["terrain_visibility"])
        self.assertTrue(any("Geographic-only" in warning for warning in result["candidates"][0]["warnings"]))

    def test_partial_dem_keeps_geographic_candidates_and_reports_missing_terrain(self):
        class FakeDataset:
            def close(self):
                pass

        def partial_elevation(_datasets, lat, lon):
            return 100.0 if lat < 37.5 else None

        with mock.patch(
            "repeater_planner._open_dem",
            return_value=([FakeDataset()], "Terrain analysis performed", None),
        ), mock.patch("repeater_planner._sample_elevation", side_effect=partial_elevation):
            result = planner.plan_repeater_sites(
                make_rows(), directory(), planner.validate_plan_request(PLAN), dem_dir="/fake-dem"
            )
        self.assertEqual(result["terrain_status"], "Terrain analysis partial")
        self.assertGreater(result["terrain_coverage"]["candidate_sites_without_elevation"], 0)
        self.assertTrue(result["candidates"])
        self.assertIn("candidate elevations are missing or invalid", result["terrain_warning"])

    def test_observed_strong_reception_overlap_is_a_cautious_penalty_proxy(self):
        candidate = {"lat": 37.5, "lon": -122.2}
        request = planner.validate_plan_request(PLAN)
        no_overlap = planner._base_candidate_score(candidate, [], [], directory(), request, 50)
        overlap = planner._base_candidate_score(
            candidate,
            [],
            [{"lat": 37.5, "lon": -122.2, "rssi": -80, "weak": False}] * 5,
            directory(),
            request,
            50,
        )
        self.assertEqual(no_overlap["score_breakdown"]["observed_strong_reception_overlap_proxy"], 100)
        self.assertEqual(overlap["score_breakdown"]["observed_strong_reception_overlap_proxy"], 0)
        self.assertLess(overlap["score"], no_overlap["score"])

    def test_grid_area_observation_and_field_limits(self):
        for invalid in (
            {**PLAN, "grid_size": 23},
            {**PLAN, "grid_size": 8},
            {**PLAN, "area": {"south": 0, "west": 0, "north": 2, "east": 2}},
            {**PLAN, "max_radius_km": 51},
            {**PLAN, "candidate_height_m": True},
        ):
            with self.subTest(invalid=invalid):
                with self.assertRaises((ValueError, planner.PlanningLimitError)):
                    planner.validate_plan_request(invalid)
        request = planner.validate_plan_request(PLAN)
        with self.assertRaises(planner.PlanningLimitError):
            planner.plan_repeater_sites([{}] * (planner.MAX_PLANNING_ROWS + 1), [], request)

    def test_scoring_weights_are_configurable_validated_and_normalized(self):
        area_only = {name: 0 for name in planner.SCORING_WEIGHTS}
        area_only["surveyed_weak_or_uncertain_area_access"] = 1
        request = planner.validate_plan_request({**PLAN, "score_weights": area_only})
        self.assertAlmostEqual(sum(request["score_weights"].values()), 1)
        self.assertEqual(request["score_weights"]["surveyed_weak_or_uncertain_area_access"], 1)
        self.assertEqual(request["score_weights"]["geographic_backhaul_potential"], 0)
        for invalid_weights in (
            {"not_a_factor": 0.5},
            {"terrain_visibility": 1.5},
            {"terrain_visibility": True},
            {name: 0 for name in planner.SCORING_WEIGHTS},
        ):
            with self.subTest(invalid_weights=invalid_weights):
                with self.assertRaises(ValueError):
                    planner.validate_plan_request({**PLAN, "score_weights": invalid_weights})

    def test_fresnel_settings_are_validated_and_defaults_are_disclosed(self):
        defaults = planner.validate_plan_request(PLAN)
        self.assertEqual(defaults["radio_frequency_mhz"], 869.0)
        self.assertEqual(defaults["radio_frequency_source"], "default_modelling_assumption")
        self.assertEqual(defaults["fresnel_clearance_fraction"], 0.6)
        self.assertEqual(
            defaults["fresnel_clearance_fraction_source"],
            "default_engineering_screening_criterion",
        )
        explicit = planner.validate_plan_request({
            **PLAN,
            "radio_frequency_mhz": 915,
            "fresnel_clearance_fraction": 0.4,
        })
        self.assertEqual(explicit["radio_frequency_mhz"], 915)
        self.assertEqual(explicit["radio_frequency_source"], "request")
        self.assertEqual(explicit["fresnel_clearance_fraction"], 0.4)
        self.assertEqual(explicit["fresnel_clearance_fraction_source"], "request")
        for invalid in (
            {**PLAN, "radio_frequency_mhz": 0},
            {**PLAN, "radio_frequency_mhz": True},
            {**PLAN, "fresnel_clearance_fraction": -0.1},
            {**PLAN, "fresnel_clearance_fraction": 1.1},
        ):
            with self.subTest(invalid=invalid):
                with self.assertRaises(ValueError):
                    planner.validate_plan_request(invalid)

    def test_rf_configuration_is_optional_validated_and_not_assumed(self):
        without_rf = planner.validate_plan_request(PLAN)
        self.assertIsNone(without_rf["rf_configuration"])
        self.assertEqual(without_rf["radio_frequency_mhz"], 869)
        supplied = planner.validate_plan_request({
            **PLAN,
            "rf_configuration": rf_configuration(),
        })
        self.assertEqual(
            supplied["rf_configuration"]["frequency_mhz"], 915
        )
        self.assertEqual(
            supplied["rf_configuration"]["existing_repeaters"][KEY]["values"][
                "transmit_power_dbm"
            ],
            14,
        )
        incomplete = planner.validate_plan_request({
            **PLAN,
            "rf_configuration": {
                "frequency_mhz": 915,
                "candidate": {"transmit_power_dbm": 20},
                "existing_repeaters": {},
            },
        })
        self.assertEqual(
            incomplete["rf_configuration"]["candidate"]["missing_parameters"],
            [
                "antenna_gain_dbi",
                "system_loss_db",
                "receiver_sensitivity_dbm",
            ],
        )

    def test_rf_configuration_rejects_out_of_range_and_nonfinite_values(self):
        invalid_configurations = [
            {"frequency_mhz": 0.09},
            {"frequency_mhz": 100_001},
            {"frequency_mhz": math.nan},
            {"frequency_mhz": math.inf},
            {"candidate": {"transmit_power_dbm": 101}},
            {"candidate": {"transmit_power_dbm": -101}},
            {"candidate": {"antenna_gain_dbi": 101}},
            {"candidate": {"system_loss_db": -0.1}},
            {"candidate": {"system_loss_db": 200.1}},
            {"candidate": {"receiver_sensitivity_dbm": -251}},
            {"candidate": {"receiver_sensitivity_dbm": 101}},
            {"candidate": {"antenna_gain_dbi": math.nan}},
            {"candidate": {"receiver_sensitivity_dbm": True}},
            {"candidate": {"unexpected": 1}},
            {"existing_repeaters": {"bad-key": {"unknown": 1}}},
        ]
        for invalid in invalid_configurations:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                planner.validate_plan_request({
                    **PLAN,
                    "rf_configuration": {
                        **rf_configuration(),
                        **invalid,
                    },
                })

    def test_fresnel_configuration_does_not_change_geometric_planner_scoring(self):
        target = {"lat": 37.5, "lon": -122.2, "category": "weak", "weight": 1}
        one = self.assess_one_candidate_terrain(
            [],
            [(True, None)],
            [target],
            request_document={**PLAN, "radio_frequency_mhz": 100},
        )
        two = self.assess_one_candidate_terrain(
            [],
            [(True, None)],
            [target],
            request_document={
                **PLAN,
                "radio_frequency_mhz": 2400,
                "fresnel_clearance_fraction": 0.9,
            },
        )
        self.assertEqual(one["score"], two["score"])
        self.assertEqual(one["score_breakdown"], two["score_breakdown"])

    def test_planner_rf_diagnostics_are_bounded_additive_and_score_invariant(self):
        class FakeDataset:
            def close(self):
                pass

        base = {
            **PLAN,
            "grid_size": 5,
            "recommendation_count": 3,
        }
        configured = {
            **base,
            "rf_configuration": rf_configuration(),
        }

        def run(document):
            with mock.patch(
                "repeater_planner._open_dem",
                return_value=([FakeDataset()], "Terrain analysis performed", None),
            ), mock.patch(
                "repeater_planner._sample_elevation", return_value=100
            ), mock.patch(
                "repeater_planner._los_analysis", return_value=los_analysis(True)
            ):
                return planner.plan_repeater_sites(
                    [],
                    directory(),
                    planner.validate_plan_request(document),
                    "/fake-dem",
                )

        without_rf = run(base)
        with_rf = run(configured)
        self.assertEqual(
            [candidate["score"] for candidate in without_rf["candidates"]],
            [candidate["score"] for candidate in with_rf["candidates"]],
        )
        self.assertEqual(
            [candidate["score_breakdown"] for candidate in without_rf["candidates"]],
            [candidate["score_breakdown"] for candidate in with_rf["candidates"]],
        )
        self.assertEqual(
            with_rf["fresnel_assumptions"]["radio_frequency_mhz"], 869
        )
        self.assertEqual(with_rf["rf_diagnostics"]["status"], "calculated")
        for candidate in with_rf["candidates"]:
            self.assertLessEqual(
                len(candidate["fresnel_backhaul_paths"]),
                planner.MAX_BACKHAUL_REPEATERS,
            )
            for path in candidate["fresnel_backhaul_paths"]:
                self.assertEqual(path["rf_diagnostics"]["status"], "calculated")
                self.assertNotIn("public_key", path)

    def test_connectivity_option_is_optional_and_strictly_boolean(self):
        self.assertFalse(
            planner.validate_plan_request(PLAN)["include_connectivity"]
        )
        self.assertTrue(
            planner.validate_plan_request({
                **PLAN, "include_connectivity": True
            })["include_connectivity"]
        )
        for invalid in (None, 0, 1, "true", []):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                planner.validate_plan_request({
                    **PLAN, "include_connectivity": invalid
                })

    def test_connectivity_diagnostics_are_additive_and_do_not_change_scores(self):
        repeaters = [
            {"public_key": KEY, "name": "A", "lat": 37.5, "lon": -122.29},
            {"public_key": KEY_B, "name": "B", "lat": 37.5, "lon": -122.28},
        ]
        packet = packet_observation(
            route_packet([KEY[:6], KEY_B[:6]]),
            id=5,
            session_id="route-session",
        )
        base_request = planner.validate_plan_request({
            **PLAN,
            "grid_size": 5,
            "recommendation_count": 3,
        })
        connected_request = planner.validate_plan_request({
            **PLAN,
            "grid_size": 5,
            "recommendation_count": 3,
            "include_connectivity": True,
        })
        without = planner.plan_repeater_sites([], repeaters, base_request)
        with mock.patch(
            "repeater_planner.extract_connectivity_evidence",
            wraps=planner.extract_connectivity_evidence,
        ) as extract, mock.patch(
            "repeater_planner.build_connectivity_graph",
            wraps=planner.build_connectivity_graph,
        ) as build:
            with_connectivity = planner.plan_repeater_sites(
                [],
                repeaters,
                connected_request,
                connectivity_rows=[packet],
                connectivity_observation_count=1,
            )

        self.assertEqual(extract.call_count, 1)
        self.assertEqual(build.call_count, 1)
        self.assertEqual(
            [candidate["score"] for candidate in without["candidates"]],
            [candidate["score"] for candidate in with_connectivity["candidates"]],
        )
        self.assertEqual(
            [
                candidate["score_breakdown"]
                for candidate in without["candidates"]
            ],
            [
                candidate["score_breakdown"]
                for candidate in with_connectivity["candidates"]
            ],
        )
        diagnostics = with_connectivity["connectivity_diagnostics"]
        self.assertEqual(diagnostics["status"], "available")
        self.assertEqual(diagnostics["scan"]["available_packet_observation_count"], 1)
        self.assertEqual(diagnostics["graph"]["directed_inferred_edge_count"], 1)
        self.assertFalse(diagnostics["radio_connectivity_verified"])
        summaries = {
            summary["public_key"]: summary
            for summary in diagnostics["repeater_summaries"]
        }
        self.assertEqual(
            summaries[KEY]["outgoing_repeater_public_keys"], [KEY_B]
        )
        self.assertEqual(
            summaries[KEY_B]["incoming_repeater_public_keys"], [KEY]
        )
        self.assertEqual(summaries[KEY]["distinct_session_count"], 1)
        self.assertIsNone(summaries[KEY]["independent_transmission_count"])
        self.assertTrue(all(
            "connectivity_diagnostics" in candidate
            for candidate in with_connectivity["candidates"]
        ))

    def test_ambiguous_route_hashes_remain_ambiguous_in_planner_diagnostics(self):
        repeaters = [
            {"public_key": ETA1_BASE, "name": "ETA1 Base", "lat": 37.5, "lon": -122.29},
            {"public_key": OTHER_82, "name": "Other 82", "lat": 37.5, "lon": -122.28},
        ]
        packet = packet_observation(
            route_packet(["82"], width=1),
            id=6,
        )
        result = planner.plan_repeater_sites(
            [],
            repeaters,
            planner.validate_plan_request({
                **PLAN,
                "grid_size": 5,
                "recommendation_count": 3,
                "include_connectivity": True,
            }),
            connectivity_rows=[packet],
            connectivity_observation_count=1,
        )
        diagnostics = result["connectivity_diagnostics"]
        summaries = {
            summary["public_key"]: summary
            for summary in diagnostics["repeater_summaries"]
        }

        self.assertEqual(diagnostics["graph"]["directed_inferred_edge_count"], 0)
        for key in (ETA1_BASE, OTHER_82):
            self.assertEqual(
                summaries[key]["route_hash_evidence_status"],
                "ambiguous_candidate_only",
            )
            self.assertFalse(summaries[key]["directory_only"])
            self.assertIsNone(summaries[key]["inferred_component_id"])

    def test_connectivity_components_use_exact_keys_and_preserve_missing_evidence(self):
        repeaters = [
            {"public_key": key, "name": key[:6], "lat": 37.5, "lon": -122.29}
            for key in (KEY, KEY_A_SHADOW, KEY_B, KEY_C, KEY_D)
        ]
        packets = [
            packet_observation(
                route_packet([KEY[:6], KEY_B[:6]]),
                id=1,
                session_id="session-one",
            ),
            packet_observation(
                route_packet([KEY_C[:6], KEY_D[:6]]),
                id=2,
                session_id="session-two",
                ts="2026-01-02T03:04:06Z",
            ),
        ]
        result = planner.plan_repeater_sites(
            [],
            repeaters,
            planner.validate_plan_request({
                **PLAN,
                "grid_size": 5,
                "recommendation_count": 3,
                "include_connectivity": True,
            }),
            connectivity_rows=packets,
            connectivity_observation_count=2,
        )
        diagnostics = result["connectivity_diagnostics"]
        summaries = {
            summary["public_key"]: summary
            for summary in diagnostics["repeater_summaries"]
        }

        self.assertEqual(diagnostics["graph"]["inferred_component_count"], 2)
        self.assertNotEqual(
            summaries[KEY]["inferred_component_id"],
            summaries[KEY_C]["inferred_component_id"],
        )
        self.assertTrue(summaries[KEY_A_SHADOW]["directory_only"])
        self.assertEqual(
            summaries[KEY]["route_hash_evidence_status"],
            "unique_hash_match_observed",
        )

    def test_connectivity_scan_limit_is_reported_without_claiming_directory_only(self):
        repeaters = [
            {"public_key": key, "name": key[:6], "lat": 37.5, "lon": -122.29}
            for key in (KEY, KEY_B, KEY_C)
        ]
        packets = [
            packet_observation(
                route_packet([KEY[:6], KEY_B[:6]]),
                id=1,
            ),
            packet_observation(
                route_packet([KEY[:6], KEY_C[:6]]),
                id=2,
                ts="2026-01-02T03:04:06Z",
            ),
        ]
        with mock.patch(
            "repeater_planner.MAX_CONNECTIVITY_DIAGNOSTIC_OBSERVATIONS", 1
        ):
            result = planner.plan_repeater_sites(
                [],
                repeaters,
                planner.validate_plan_request({
                    **PLAN,
                    "grid_size": 5,
                    "recommendation_count": 3,
                    "include_connectivity": True,
                }),
                connectivity_rows=packets,
            )
        diagnostics = result["connectivity_diagnostics"]
        summary_by_key = {
            summary["public_key"]: summary
            for summary in diagnostics["repeater_summaries"]
        }

        self.assertEqual(diagnostics["status"], "partial")
        self.assertTrue(diagnostics["scan"]["capped"])
        self.assertEqual(diagnostics["scan"]["observations_scanned"], 1)
        self.assertEqual(
            summary_by_key[KEY_C]["route_hash_evidence_status"],
            "not_seen_in_capped_scan",
        )
        self.assertIsNone(summary_by_key[KEY_C]["directory_only"])

    def test_connectivity_diagnostics_support_empty_directory_and_unknown_hops(self):
        packet = packet_observation(
            route_packet(["deadbe", "deadbf"]),
        )
        result = planner.plan_repeater_sites(
            [],
            [],
            planner.validate_plan_request({
                **PLAN,
                "grid_size": 5,
                "recommendation_count": 3,
                "include_connectivity": True,
            }),
            connectivity_rows=[packet],
            connectivity_observation_count=1,
        )
        diagnostics = result["connectivity_diagnostics"]

        self.assertEqual(diagnostics["status"], "available")
        self.assertEqual(diagnostics["graph"]["directed_inferred_edge_count"], 0)
        self.assertEqual(diagnostics["graph"]["unresolved_hop_count"], 2)
        self.assertEqual(diagnostics["graph"]["unresolved_adjacency_count"], 1)
        self.assertEqual(diagnostics["repeater_summaries"], [])
        self.assertTrue(any("directory is empty" in warning for warning in diagnostics["warnings"]))

    def test_connectivity_diagnostics_treat_empty_observation_store_as_supported(self):
        result = planner.plan_repeater_sites(
            [],
            [],
            planner.validate_plan_request({
                **PLAN,
                "grid_size": 5,
                "recommendation_count": 3,
                "include_connectivity": True,
            }),
            connectivity_rows=[],
            connectivity_observation_count=0,
        )
        diagnostics = result["connectivity_diagnostics"]

        self.assertEqual(diagnostics["status"], "no_packet_observations")
        self.assertEqual(diagnostics["scan"]["available_packet_observation_count"], 0)
        self.assertEqual(diagnostics["graph"]["directed_inferred_edge_count"], 0)
        self.assertEqual(diagnostics["repeater_summaries"], [])

    def test_api_is_read_only_and_returns_bounded_plan(self):
        with server.connect() as connection:
            connection.execute(
                "INSERT INTO repeaters(public_key,name,lat,lon) VALUES(?,?,?,?)",
                (KEY, "Existing relay", 37.5, -122.29),
            )
            for row in make_rows():
                connection.execute(
                    """INSERT INTO observations
                       (kind,ts,lat,lon,rssi,snr,payload_hex,node_id,session_id)
                       VALUES(?,?,?,?,?,?,?,?,?)""",
                    tuple(row[name] for name in (
                        "kind", "ts", "lat", "lon", "rssi", "snr",
                        "payload_hex", "node_id", "session_id",
                    )),
                )
            before_counts = (
                connection.execute("SELECT COUNT(*) FROM observations").fetchone()[0],
                connection.execute("SELECT COUNT(*) FROM sessions").fetchone()[0],
                connection.execute("SELECT COUNT(*) FROM repeaters").fetchone()[0],
            )
            before_schema = {
                row["name"]: tuple(column["name"] for column in connection.execute(f"PRAGMA table_info({row['name']})"))
                for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }

        response = self.client.post("/api/lab/plan", json=PLAN)
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertIn("candidates", response.get_json())
        self.assertEqual(
            response.get_json()["fresnel_assumptions"]["radio_frequency_mhz"],
            planner.DEFAULT_RADIO_FREQUENCY_MHZ,
        )
        self.assertEqual(
            response.get_json()["fresnel_assumptions"]["frequency_basis"],
            "default_modelling_assumption",
        )
        self.assertEqual(response.get_json()["rf_diagnostics"]["status"], "unavailable")
        self.assertNotIn("connectivity_diagnostics", response.get_json())
        with server.connect() as connection:
            after_counts = (
                connection.execute("SELECT COUNT(*) FROM observations").fetchone()[0],
                connection.execute("SELECT COUNT(*) FROM sessions").fetchone()[0],
                connection.execute("SELECT COUNT(*) FROM repeaters").fetchone()[0],
            )
            after_schema = {
                row["name"]: tuple(column["name"] for column in connection.execute(f"PRAGMA table_info({row['name']})"))
                for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }
        self.assertEqual(after_counts, before_counts)
        self.assertEqual(after_schema, before_schema)

    def test_api_optionally_returns_bounded_inferred_connectivity_diagnostics(self):
        repeaters = [
            (KEY, "Existing A", 37.5, -122.29),
            (KEY_B, "Existing B", 37.5, -122.28),
        ]
        payload = route_packet([KEY[:6], KEY_B[:6]])
        with server.connect() as connection:
            connection.executemany(
                "INSERT INTO repeaters(public_key,name,lat,lon) VALUES(?,?,?,?)",
                repeaters,
            )
            connection.execute(
                """INSERT INTO observations
                   (kind,ts,lat,lon,rssi,snr,payload_hex,node_id,session_id)
                   VALUES(?,?,?,?,?,?,?,?,?)""",
                (
                    "packet",
                    "2026-01-02T03:04:05Z",
                    37.5,
                    -122.2,
                    -90,
                    4,
                    payload,
                    "receiver-a",
                    "route-session",
                ),
            )

        response = self.client.post(
            "/api/lab/plan",
            json={
                **PLAN,
                "grid_size": 5,
                "recommendation_count": 3,
                "include_connectivity": True,
            },
        )
        self.assertEqual(response.status_code, 200, response.get_json())
        result = response.get_json()
        diagnostics = result["connectivity_diagnostics"]
        summaries = {
            summary["public_key"]: summary
            for summary in diagnostics["repeater_summaries"]
        }

        self.assertEqual(diagnostics["status"], "available")
        self.assertFalse(diagnostics["scan"]["capped"])
        self.assertEqual(diagnostics["scan"]["available_packet_observation_count"], 1)
        self.assertEqual(diagnostics["graph"]["directed_inferred_edge_count"], 1)
        self.assertEqual(
            summaries[KEY]["outgoing_repeater_public_keys"], [KEY_B]
        )
        self.assertFalse(diagnostics["radio_connectivity_verified"])
        self.assertNotIn(payload, response.get_data(as_text=True))
        self.assertNotIn("observation_id", diagnostics)
        self.assertTrue(all(
            "connectivity_diagnostics" in candidate
            for candidate in result["candidates"]
        ))

    def test_selected_candidate_coverage_is_optional_and_preserves_legacy_score(self):
        with mock.patch(
            "app._open_dem",
            return_value=([], "Terrain unavailable", "No local DEM data"),
        ):
            baseline_response = self.client.post("/api/lab/plan", json=PLAN)
            self.assertEqual(
                baseline_response.status_code, 200, baseline_response.get_json()
            )
            baseline = baseline_response.get_json()
            selected = baseline["candidates"][0]
            coverage_request = {
                **PLAN,
                "coverage_assessment": {
                    "candidate": {
                        "lat": selected["lat"],
                        "lon": selected["lon"],
                    },
                    "settings": {
                        "boundary": AREA,
                        "cell_size_m": 20_000,
                        "active_repeater_ids": [],
                        "receiver_antenna_height_m": 3,
                        "radio_frequency_mhz": 868,
                        "fresnel_clearance_fraction": 0.6,
                        "required_link_margin_db": 0,
                    },
                },
            }
            integrated_response = self.client.post(
                "/api/lab/plan", json=coverage_request
            )

        self.assertEqual(
            integrated_response.status_code, 200, integrated_response.get_json()
        )
        integrated = integrated_response.get_json()
        self.assertEqual(
            integrated["coverage_assessment"]["candidate"]["legacy_score"],
            selected["score"],
        )
        self.assertIn(
            "not alter the legacy planner score",
            integrated["coverage_assessment"]["note"],
        )
        self.assertEqual(
            integrated["candidates"][0]["score"],
            baseline["candidates"][0]["score"],
        )
        self.assertEqual(
            integrated["candidates"][0]["legacy_score"],
            baseline["candidates"][0]["score"],
        )
        self.assertEqual(
            integrated["coverage_assessment"]["result"]["existing_scenario_pass_area_m2"],
            0,
        )
        self.assertGreater(
            integrated["coverage_assessment"]["result"][
                "proposed_local_unassessed_area_m2"
            ],
            0,
        )
        self.assertFalse(
            integrated["coverage_assessment"]["result"]["candidate_backhaul"][
                "historical_graph_used_as_active_backhaul_evidence"
            ]
        )
        self.assertIn(
            "An absent active repeater scenario is unknown; an explicit empty active set models zero existing repeaters.",
            integrated["coverage_assessment"]["result"]["assumptions"],
        )

    def test_planner_coverage_rejects_sites_not_returned_as_candidates(self):
        request = {
            **PLAN,
            "coverage_assessment": {
                "candidate": {"lat": 37.5, "lon": -122.2},
                "settings": {
                    "boundary": AREA,
                    "cell_size_m": 20_000,
                    "active_repeater_ids": [],
                    "receiver_antenna_height_m": 3,
                    "radio_frequency_mhz": 868,
                    "fresnel_clearance_fraction": 0.6,
                    "required_link_margin_db": 0,
                },
            },
        }
        with mock.patch(
            "app._open_dem",
            return_value=([], "Terrain unavailable", "No local DEM data"),
        ):
            response = self.client.post("/api/lab/plan", json=request)
        self.assertEqual(response.status_code, 422, response.get_json())

    def test_api_validates_input_and_preserves_existing_coverage_api(self):
        self.assertEqual(self.client.post("/api/lab/plan", json=[]).status_code, 400)
        self.assertEqual(
            self.client.post("/api/lab/plan", json={**PLAN, "grid_size": 23}).status_code,
            400,
        )
        self.assertEqual(self.client.get("/api/coverage").status_code, 200)
        self.assertEqual(self.client.get("/health").get_json(), {"status": "ok"})

    def test_candidate_connections_classify_clear_blocked_and_missing_dem(self):
        class FakeDataset:
            def close(self):
                pass

        candidate = {"lat": 37.5, "lon": -122.2}
        request = planner.validate_connection_request({
            "candidate": candidate,
            "area": AREA,
            "candidate_height_m": 12,
            "existing_height_m": 10,
            "max_radius_km": 15,
        })
        repeaters = [
            {"name": "Clear relay", "lat": 37.5, "lon": -122.21},
            {"name": "Blocked relay", "lat": 37.5, "lon": -122.22},
            {"name": "No coverage relay", "lat": 37.5, "lon": -122.23},
        ]
        with mock.patch(
            "repeater_planner._open_dem",
            return_value=([FakeDataset()], "Terrain analysis performed", None),
        ), mock.patch(
            "repeater_planner._los_analysis",
            side_effect=[
                los_analysis(True),
                los_analysis(False),
                los_analysis(None, "dem_missing"),
            ],
        ):
            result = planner.assess_candidate_connections(candidate, repeaters, request, "/fake-dem")
        self.assertEqual(
            [connection["status"] for connection in result["connections"]],
            ["terrain_clear", "terrain_blocked", "terrain_unavailable"],
        )
        self.assertEqual(result["counts"], {
            "terrain_clear": 1,
            "terrain_blocked": 1,
            "unassessed": 0,
            "terrain_unavailable": 1,
        })
        self.assertEqual(result["connections"][0]["name"], "Clear relay")
        self.assertGreater(result["connections"][1]["distance_km"], result["connections"][0]["distance_km"])
        self.assertEqual(result["antenna_heights_m"], {"candidate": 12, "existing_repeater": 10})
        self.assertTrue(all(
            connection["rf_diagnostics"]["status"] == "unavailable"
            for connection in result["connections"]
        ))

        with mock.patch(
            "repeater_planner._open_dem",
            return_value=([], "Terrain unavailable", "No DEM"),
        ), mock.patch("repeater_planner._los_analysis") as los:
            unavailable = planner.assess_candidate_connections(candidate, repeaters[:1], request)
        los.assert_not_called()
        self.assertEqual(unavailable["connections"][0]["status"], "terrain_unavailable")
        self.assertIn("No usable local DEM", unavailable["connections"][0]["detail"])

        with mock.patch(
            "repeater_planner._open_dem",
            return_value=([FakeDataset()], "Terrain analysis performed", None),
        ), mock.patch("repeater_planner._los") as los, mock.patch(
            "repeater_planner.time.monotonic",
            side_effect=[0, planner.CONNECTION_TIME_LIMIT_SECONDS + 1],
        ):
            unassessed = planner.assess_candidate_connections(candidate, repeaters[:1], request, "/fake-dem")
        los.assert_not_called()
        self.assertEqual(unassessed["connections"][0]["status"], "unassessed")

    def test_candidate_connection_rf_diagnostics_reuse_terrain_and_fresnel_results(self):
        class FakeDataset:
            def close(self):
                pass

        candidate = {"lat": 37.5, "lon": -122.2}
        key = "cc" + "33" * 31
        configuration = rf_configuration((key,))
        request = planner.validate_connection_request({
            "candidate": candidate,
            "area": AREA,
            "candidate_height_m": 12,
            "existing_height_m": 10,
            "max_radius_km": 15,
            "rf_configuration": configuration,
        })
        repeater = {
            "public_key": key,
            "name": "Configured relay",
            "lat": 37.5,
            "lon": -122.21,
        }
        cases = (
            (los_analysis(True), "terrain_clear", "sufficient_fresnel_clearance"),
            (
                {
                    **los_analysis(True),
                    "fresnel_status": "insufficient_fresnel_clearance",
                    "minimum_fresnel_clearance_m": 1.0,
                    "minimum_fresnel_clearance_ratio": 0.1,
                },
                "terrain_clear",
                "insufficient_fresnel_clearance",
            ),
            (los_analysis(False), "terrain_blocked", "geometric_los_blocked"),
        )
        for analysis, expected_los, expected_fresnel in cases:
            with self.subTest(fresnel=expected_fresnel), mock.patch(
                "repeater_planner._open_dem",
                return_value=([FakeDataset()], "Terrain analysis performed", None),
            ), mock.patch(
                "repeater_planner._los_analysis", return_value=analysis
            ):
                result = planner.assess_candidate_connections(
                    candidate, [repeater], request, "/fake-dem"
                )
            diagnostic = result["connections"][0]["rf_diagnostics"]
            self.assertEqual(diagnostic["status"], "calculated")
            self.assertEqual(diagnostic["terrain_los_status"], expected_los)
            self.assertEqual(diagnostic["fresnel_status"], expected_fresnel)
            self.assertAlmostEqual(
                diagnostic["distance_m"],
                result["connections"][0]["distance_km"] * 1000,
            )
            self.assertGreater(diagnostic["free_space_path_loss_db"], 0)
            self.assertNotEqual(
                diagnostic["candidate_to_repeater"]["link_margin_db"],
                diagnostic["repeater_to_candidate"]["link_margin_db"],
            )
            self.assertEqual(
                diagnostic["minimum_bidirectional_margin_db"],
                min(
                    diagnostic["candidate_to_repeater"]["link_margin_db"],
                    diagnostic["repeater_to_candidate"]["link_margin_db"],
                ),
            )
            self.assertNotIn("public_key", result["connections"][0])

        weak_configuration = rf_configuration((key,))
        weak_configuration["candidate"].update({
            "transmit_power_dbm": -100,
            "antenna_gain_dbi": -100,
            "system_loss_db": 200,
            "receiver_sensitivity_dbm": -100,
        })
        weak_request = planner.validate_connection_request({
            "candidate": candidate,
            "area": AREA,
            "candidate_height_m": 12,
            "existing_height_m": 10,
            "max_radius_km": 15,
            "rf_configuration": weak_configuration,
        })
        with mock.patch(
            "repeater_planner._open_dem",
            return_value=([FakeDataset()], "Terrain analysis performed", None),
        ), mock.patch(
            "repeater_planner._los_analysis", return_value=los_analysis(True)
        ):
            weak_result = planner.assess_candidate_connections(
                candidate, [repeater], weak_request, "/fake-dem"
            )
        weak_diagnostic = weak_result["connections"][0]["rf_diagnostics"]
        self.assertEqual(weak_diagnostic["status"], "calculated")
        self.assertLess(
            weak_diagnostic["candidate_to_repeater"]["link_margin_db"], 0
        )
        self.assertLess(
            weak_diagnostic["repeater_to_candidate"]["link_margin_db"], 0
        )

    def test_rf_diagnostics_remain_unavailable_or_unassessed_for_incomplete_paths(self):
        class FakeDataset:
            def close(self):
                pass

        candidate = {"lat": 37.5, "lon": -122.2}
        key = "dd" + "44" * 31
        repeater = {
            "public_key": key,
            "name": "Configured relay",
            "lat": 37.5,
            "lon": -122.21,
        }
        body = {
            "candidate": candidate,
            "area": AREA,
            "candidate_height_m": 12,
            "existing_height_m": 10,
            "max_radius_km": 15,
            "rf_configuration": rf_configuration((key,)),
        }
        request = planner.validate_connection_request(body)
        missing_profile_request = planner.validate_connection_request({
            **body,
            "rf_configuration": {
                "frequency_mhz": 915,
                "candidate": rf_configuration((key,))["candidate"],
            },
        })
        with mock.patch(
            "repeater_planner._open_dem",
            return_value=([FakeDataset()], "Terrain analysis performed", None),
        ), mock.patch(
            "repeater_planner._los_analysis", return_value=los_analysis(True)
        ):
            missing_profile_result = planner.assess_candidate_connections(
                candidate, [repeater], missing_profile_request, "/fake-dem"
            )
        missing_profile = missing_profile_result["connections"][0]["rf_diagnostics"]
        self.assertEqual(missing_profile["status"], "unavailable")
        self.assertEqual(missing_profile["reason"], "radio_parameters_missing")
        self.assertIn(
            "existing_repeater.radio_profile",
            missing_profile["missing_parameters"],
        )

        with mock.patch(
            "repeater_planner._open_dem",
            return_value=([], "Terrain unavailable", "No DEM"),
        ):
            missing_dem = planner.assess_candidate_connections(
                candidate, [repeater], request
            )
        missing = missing_dem["connections"][0]["rf_diagnostics"]
        self.assertEqual(missing["status"], "unavailable")
        self.assertEqual(missing["terrain_los_status"], "terrain_unavailable")
        self.assertEqual(missing["terrain_failure_reason"], "dem_missing")

        def exhausted_analysis(*_args, budget, **_kwargs):
            budget.mark_unassessed("work_budget_exhausted")
            return los_analysis(None, "work_budget_exhausted")

        with mock.patch(
            "repeater_planner._open_dem",
            return_value=([FakeDataset()], "Terrain analysis performed", None),
        ), mock.patch(
            "repeater_planner._los_analysis", side_effect=exhausted_analysis
        ):
            limited = planner.assess_candidate_connections(
                candidate, [repeater], request, "/fake-dem"
            )
        limited_diagnostic = limited["connections"][0]["rf_diagnostics"]
        self.assertEqual(limited_diagnostic["status"], "unassessed")
        self.assertEqual(
            limited_diagnostic["reason"], "work_budget_exhausted"
        )
        with mock.patch(
            "repeater_planner._open_dem",
            return_value=([FakeDataset()], "Terrain analysis performed", None),
        ), mock.patch(
            "repeater_planner._los_analysis"
        ) as los, mock.patch(
            "repeater_planner.time.monotonic",
            side_effect=[0, planner.CONNECTION_TIME_LIMIT_SECONDS + 1],
        ):
            deadline_limited = planner.assess_candidate_connections(
                candidate, [repeater], request, "/fake-dem"
            )
        los.assert_not_called()
        deadline_diagnostic = deadline_limited["connections"][0]["rf_diagnostics"]
        self.assertEqual(deadline_diagnostic["status"], "unassessed")
        self.assertEqual(
            deadline_diagnostic["reason"], "deadline_exhausted"
        )

    def test_candidate_connections_filter_radius_and_enforce_assessment_limit(self):
        class FakeDataset:
            def close(self):
                pass

        candidate = {"lat": 37.5, "lon": -122.2}
        request = planner.validate_connection_request({
            "candidate": candidate,
            "area": AREA,
            "candidate_height_m": 12,
            "existing_height_m": 10,
            "max_radius_km": 15,
        })
        repeaters = [
            {"name": f"Relay {index:02}", "lat": 37.5, "lon": -122.2 - index * 0.0001}
            for index in range(planner.MAX_CONNECTION_ASSESSMENTS + 5)
        ]
        repeaters.append({"name": "Out of radius", "lat": 37.5, "lon": -122.6})
        with mock.patch(
            "repeater_planner._open_dem",
            return_value=([FakeDataset()], "Terrain analysis performed", None),
        ), mock.patch(
            "repeater_planner._los_analysis",
            return_value=los_analysis(True),
        ) as los:
            result = planner.assess_candidate_connections(candidate, repeaters, request, "/fake-dem")
        self.assertEqual(los.call_count, planner.MAX_CONNECTION_ASSESSMENTS)
        self.assertEqual(result["assessment_count"], planner.MAX_CONNECTION_ASSESSMENTS)
        self.assertEqual(result["connection_count"], planner.MAX_CONNECTION_ASSESSMENTS + 5)
        self.assertEqual(result["omitted_connection_count"], 5)
        self.assertEqual(result["counts"]["unassessed"], 5)
        self.assertNotIn("Out of radius", [item["name"] for item in result["connections"]])
        self.assertEqual(result["connections"][0]["name"], "Relay 00")

    def test_candidate_connections_api_validates_read_only_and_preserves_coverage(self):
        class FakeDataset:
            def close(self):
                pass

        with server.connect() as connection:
            connection.executemany(
                "INSERT INTO repeaters(public_key,name,lat,lon) VALUES(?,?,?,?)",
                [
                    (KEY, "Existing relay", 37.5, -122.29),
                    ("bb" + "22" * 31, "Nearby relay", 37.5, -122.28),
                ],
            )
            before = (
                connection.execute("SELECT COUNT(*) FROM observations").fetchone()[0],
                connection.execute("SELECT COUNT(*) FROM sessions").fetchone()[0],
                connection.execute("SELECT COUNT(*) FROM repeaters").fetchone()[0],
            )
        body = {
            "candidate": {"lat": 37.5, "lon": -122.2},
            "area": AREA,
            "candidate_height_m": 12,
            "existing_height_m": 10,
            "max_radius_km": 15,
            "radio_frequency_mhz": 915,
            "fresnel_clearance_fraction": 0.5,
            "rf_configuration": rf_configuration(
                (KEY, "bb" + "22" * 31)
            ),
        }
        with mock.patch(
            "repeater_planner._open_dem",
            return_value=([FakeDataset()], "Terrain analysis performed", None),
        ), mock.patch("repeater_planner._los_analysis", return_value=los_analysis(True)):
            response = self.client.post("/api/lab/connections", json=body)
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertEqual([item["name"] for item in response.get_json()["connections"]], [
            "Nearby relay", "Existing relay",
        ])
        self.assertTrue(all(item["status"] == "terrain_clear" for item in response.get_json()["connections"]))
        self.assertEqual(
            response.get_json()["fresnel_assumptions"]["radio_frequency_mhz"],
            915,
        )
        self.assertEqual(
            response.get_json()["fresnel_assumptions"]["clearance_fraction"],
            0.5,
        )
        self.assertEqual(
            response.get_json()["rf_diagnostics"]["status"], "calculated"
        )
        self.assertTrue(all(
            connection["rf_diagnostics"]["status"] == "calculated"
            for connection in response.get_json()["connections"]
        ))
        self.assertTrue(all(
            "public_key" not in connection
            for connection in response.get_json()["connections"]
        ))
        self.assertEqual(self.client.get("/api/coverage").status_code, 200)
        invalid = self.client.post(
            "/api/lab/connections",
            json={
                **body,
                "candidate": {"lat": 38, "lon": -122.2},
            },
        )
        self.assertEqual(invalid.status_code, 400)
        invalid_radio = self.client.post(
            "/api/lab/connections",
            json={
                **body,
                "rf_configuration": {
                    **rf_configuration((KEY, "bb" + "22" * 31)),
                    "frequency_mhz": 0,
                },
            },
        )
        self.assertEqual(invalid_radio.status_code, 400)
        with server.connect() as connection:
            after = (
                connection.execute("SELECT COUNT(*) FROM observations").fetchone()[0],
                connection.execute("SELECT COUNT(*) FROM sessions").fetchone()[0],
                connection.execute("SELECT COUNT(*) FROM repeaters").fetchone()[0],
            )
        self.assertEqual(after, before)

    def test_hillshade_endpoint_returns_bounded_transparent_png_and_coverage(self):
        memory = MemoryFile()
        dataset = memory.open(
            driver="GTiff",
            width=100,
            height=100,
            count=1,
            dtype="float32",
            crs="EPSG:27700",
            transform=from_origin(400_000, 220_000, 50, 50),
            nodata=-9999,
        )
        values = np.indices((100, 100))[0].astype("float32") + 120
        values[:, 50:] = -9999
        dataset.write(values, 1)
        west, south, east, north = transform_bounds(
            "EPSG:27700", "EPSG:4326", 400_000, 215_000, 405_000, 220_000
        )
        query = {
            "south": south,
            "west": west,
            "north": north,
            "east": east,
        }
        try:
            with mock.patch(
                "app._open_dem",
                return_value=([dataset], "Terrain analysis performed", None),
            ):
                response = self.client.get("/api/lab/terrain/hillshade.png", query_string=query)
            self.assertEqual(response.status_code, 200, response.get_json())
            self.assertEqual(response.mimetype, "image/png")
            self.assertTrue(response.data.startswith(b"\x89PNG\r\n\x1a\n"))
            self.assertLess(float(response.headers["X-DEM-Coverage-Percent"]), 100)
        finally:
            dataset.close()
            memory.close()

    def test_hillshade_endpoint_reports_unavailable_dem_invalid_bounds_and_limits(self):
        with mock.patch("app._open_dem", return_value=([], "Terrain unavailable", "No DEM")):
            missing = self.client.get(
                "/api/lab/terrain/hillshade.png",
                query_string={"south": 51.5, "west": -1.8, "north": 51.7, "east": -1.5},
            )
        self.assertEqual(missing.status_code, 404)
        self.assertEqual(
            self.client.get("/api/lab/terrain/hillshade.png").status_code,
            400,
        )
        too_large = self.client.get(
            "/api/lab/terrain/hillshade.png",
            query_string={"south": 51, "west": -2, "north": 52, "east": -1},
        )
        self.assertEqual(too_large.status_code, 413)

    def test_planner_ui_has_responsive_map_candidate_and_hillshade_controls(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        template = response.get_data(as_text=True)
        for marker in (
            'id="mapView"',
            'id="plannerMapPanel"',
            'max-height:75vh',
            '@media(max-width:760px)',
            'grid-template-rows:max-content max-content max-content',
            'grid-template-rows:max(52vh,340px) max-content',
            'width:min(32vw,260px)',
            'id="hillshadeToggle"',
            'aria-label="Map legend"',
            'function selectCandidate(rank)',
            "marker.setIcon(candidateIcon(item,item.rank===rank))",
            "function showAllCandidates()",
            "fetch('/api/lab/connections'",
            'id="showAllCandidates"',
            "Terrain unavailable",
            "visibility-clear",
            "labMap.closePopup()",
            "focusConnections",
            "marker.setOpacity(item.rank===rank?1:.24)",
            "layers.candidates.addTo(labMap);layers.repeaters.addTo(labMap)",
            "grid-template-columns:repeat(2,minmax(0,1fr))",
            "labMap.invalidateSize({pan:false})",
            "No candidates were returned for this area and evidence.",
            'id="coverageGainPanel"',
            'id="coverageBoundaryMode"',
            'id="coverageScenario"',
            'id="coverageRepeaterList"',
            'id="runCoverageAssessment"',
            'id="coverageAdvanced"',
            'id="coverageExampleProfile"',
            "coverageExampleProfile').addEventListener('click'",
            "candidateRadioSensitivity:'-120'",
            "receiverRadioSensitivity:'-120'",
            'id="candidateRadioGain"',
            'id="receiverRadioGain"',
            'id="existingRadioGain"',
            'value="869"',
            'value="0.6"',
            'value="22"',
            "scheduleAutomaticCoverage(candidate);",
            "runSelectedCandidateCoverage({automatic:true})",
            "localStorage.setItem(coverageSettingsStorageKey",
            "signal:controller.signal",
            "coverageAbortController.abort()",
            "if(version!==coverageRequestVersion)return;",
            "coverageResultCache",
            "fetch('/api/lab/coverage-assessment'",
            "profile.transmit_antenna_gain_dbi=gain;",
            "profile.receive_antenna_gain_dbi=gain;",
            'id="coverageComparisonPanel"',
            'id="coverageComparisonCandidateList"',
            'id="runCoverageComparison"',
            "fetch('/api/lab/coverage-assessment/compare'",
            "Conditional modelled coverage comparison · not ranked",
            "Comparison reports per-site totals and shows the assessment boundary only.",
            "Coverage assessment sample points",
            "weighted representative sample points",
            "Modelled overlap",
            "Unknown / unresolved",
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, template)
        self.assertNotIn('id="candidateRadioTxGain"', template)
        self.assertNotIn('id="candidateRadioRxGain"', template)
        selected_candidate = template.split(
            "function selectCandidate(rank){", 1
        )[1].split("function renderCandidateList(result){", 1)[0]
        self.assertIn("scheduleAutomaticCoverage(candidate);", selected_candidate)


if __name__ == "__main__":
    unittest.main()
