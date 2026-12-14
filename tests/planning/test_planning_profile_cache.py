from unittest.mock import patch
import planning.repeater_planner as planner
from planning.assessment_service import _RequestProfileCache


def test_profile_reuse_preserves_height_and_budget():
    cache = _RequestProfileCache()
    ds = object()
    first, second = (51.5, -1.8), (51.51, -1.8)
    def fractions(datasets, first, second, budget, deadline):
        assert budget.charge(5)
        return [0., .5, 1.]
    def evaluate(first, second, fractions, elevations, h1, h2, *args):
        return (tuple(fractions), tuple(elevations), h1, h2)
    with patch.object(planner, '_los_sampling_fractions', side_effect=fractions) as sample, patch.object(planner, '_sample_path_elevations', return_value=[100., 110., 100.]), patch.object(planner, '_evaluate_sampled_los_profile', side_effect=evaluate):
        a = planner._TerrainWorkBudget(100)
        b = planner._TerrainWorkBudget(100)
        a.c3_profile_cache = b.c3_profile_cache = cache
        r1 = planner._los_analysis([ds], first, second, 5, 2, budget=a)
        r2 = planner._los_analysis([ds], first, second, 12, 2, budget=b)
        assert sample.call_count == 1
        assert a.remaining == b.remaining == 92
        assert r1[:2] == r2[:2]
        assert r1[2:] == (5, 2) and r2[2:] == (12, 2)
        c = planner._TerrainWorkBudget(4)
        c.c3_profile_cache = cache
        # Insufficient cache-hit budget must take the original path.
        def exhausted(datasets, first, second, budget, deadline):
            assert not budget.charge(5)
            return None
        sample.side_effect = exhausted
        result = planner._los_analysis([ds], first, second, 12, 2, budget=c)
        assert result['terrain_failure_reason'] == 'work_budget_exhausted'
        assert sample.call_count == 2
