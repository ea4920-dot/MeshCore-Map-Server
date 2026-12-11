from stage_c3_fixed_optimizer import choose_installations


def test_numeric_rf_cell_ids_and_weights():
    options = [
        {
            "site_id": "A",
            "height_m": 5,
            "lat": 51.55,
            "lon": -1.75,
            "cells": {
                101: [1000000, "pass"],
                102: [1000000, "fail"],
            },
        },
        {
            "site_id": "B",
            "height_m": 8,
            "lat": 51.56,
            "lon": -1.76,
            "cells": {
                101: [1000000, "fail"],
                102: [1000000, "pass"],
            },
        },
    ]

    result = choose_installations(
        options,
        {101: 1.0, 102: 2.0},
        top_n=2,
    )

    assert [s["site_id"] for s in result["selected"]] == ["B", "A"]
    assert result["total_distinct_modelled_area_m2"] == 2000000
    assert result["total_weighted_area_m2_equivalent"] == 3000000
