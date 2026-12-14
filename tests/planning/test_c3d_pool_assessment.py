from stage_c3_pool_assessment import assess_candidate_pool
import pytest

BASE={'cell_size_m':1000,'proposed_repeater':{'antenna_height_m':8}}
POOL=[{'id':str(i),'lat':51+i*.001,'lon':-1.8} for i in range(3)]

def response(cells,work=10,complete=True):
    return {'status':'available' if complete else 'incomplete',
            'computation_limits':{'status':'not_reached' if complete else 'reached'},
            'terrain_work_units_consumed':work,'candidate_backhaul':{'state':'unknown'},
            'cells':[{'cell_id':i,'area_m2':1000000,'existing_state':'unknown',
                      'proposed_local_state':'pass' if i in cells else 'fail'} for i in range(3)]}

def test_marginal_diversity_and_no_network_gain_claim():
    results={'0':response({0,1}),'1':response({0,1}),'2':response({2})}
    out=assess_candidate_pool(POOL,BASE,lambda req,**kw: results[str(round((req['proposed_repeater']['coordinates'][0]-51)/.001))],top_n=3)
    assert out['complete_count']==3
    assert {out['selected'][0]['id'],out['selected'][1]['id']}=={'0','2'} or {out['selected'][0]['id'],out['selected'][1]['id']}=={'1','2'}
    assert 'verified network gain' in out['note']

def test_incomplete_excluded_and_work_budget():
    seq=iter([response({0},work=10,complete=False),response({1},work=10)])
    out=assess_candidate_pool(POOL,BASE,lambda req,**kw: next(seq),max_total_work_units=20)
    assert out['assessed_count']==2
    assert out['complete_count']==1
    assert len(out['skipped'])==1
    assert out['incomplete'][0]['id']=='0'

def test_reject_wrong_resolution_and_unbounded_work():
    with pytest.raises(ValueError,match='1000'):
        assess_candidate_pool(POOL,{'cell_size_m':3000},lambda req,**kw:response({0}))
    with pytest.raises(ValueError,match='bounded'):
        assess_candidate_pool(POOL,BASE,lambda req,**kw:response({0},work=1000000),per_site_work_units=10)

def test_grid_mismatch_rejected():
    seq=iter([response({0}),response({1})])
    second=response({1});second['cells'][0]['area_m2']=123
    seq=iter([response({0}),second])
    with pytest.raises(ValueError,match='grids'):
        assess_candidate_pool(POOL[:2],BASE,lambda req,**kw:next(seq))
