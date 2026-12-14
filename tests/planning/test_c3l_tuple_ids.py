from stage_c3_fixed_optimizer import choose_installations


def test_native_tuple_rf_cell_ids():
    options = [
        {
            "site_id": "A",
            "height_m": 5,
            "lat": 51.55,
            "lon": -1.75,
            "cells": {
                (-1, -1): [1000000, "pass"],
                (-1, -2): [1000000, "fail"],
            },
        },
        {
            "site_id": "B",
            "height_m": 8,
            "lat": 51.56,
            "lon": -1.76,
            "cells": {
                (-1, -1): [1000000, "fail"],
                (-1, -2): [1000000, "pass"],
            },
        },
    ]

    result = choose_installations(
        options,
        {(-1, -1): 1.0, (-1, -2): 2.0},
        top_n=2,
    )

    assert [s["site_id"] for s in result["selected"]] == ["B", "A"]
    assert result["total_distinct_modelled_area_m2"] == 2000000
    assert result["total_weighted_area_m2_equivalent"] == 3000000
