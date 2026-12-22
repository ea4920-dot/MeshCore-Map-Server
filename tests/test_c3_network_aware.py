from stage_c3_assessment_service import connected_cells, network_scenario
from stage_c3_practical_selection import select_practical_installations


def test_connected_gain_excludes_overlap_and_unknown_without_weak_evidence():
    cells = [dict(cell_id=i, area_m2=100, existing_state=state, proposed_local_state='pass')
             for i,state in enumerate(['pass','fail','unknown','pass','unassessed'])]
    weights = {3: 1.5}
    mapping = connected_cells(cells, 'pass', weights)
    assert [i for i,v in mapping.items() if v[1]=='pass'] == [1,3]
    assert all(v[1]=='fail' for v in connected_cells(cells,'unknown',weights).values())
    assert all(v[1]=='fail' for v in connected_cells(cells,'fail',weights).values())
    options = [dict(site_id='isolated',lat=0,lon=0,height_m=8,cells=connected_cells(cells,'fail',weights)),
               dict(site_id='linked',lat=0,lon=0,height_m=8,cells=mapping)]
    assert select_practical_installations(options,weights)['selected'][0]['site_id']=='linked'


def test_directory_only_and_ambiguous_not_selected(monkeypatch):
    import stage_c3_assessment_service as service
    a,b = 'a'*64,'b'*64
    directory=[dict(public_key=a,name='Observed'),dict(public_key=b,name='Directory')]
    monkeypatch.setattr(service,'summarize_observed_repeaters',lambda *args, **kwargs: {'repeaters':[dict(public_key=a,unique_last_hop_observations=3,survey_sessions=2)],'ambiguous_observations':4})
    ids, info = network_scenario([],directory,directory,{}, {},now=0)
    assert ids==[a] and info['verified_connectivity'] is False
    assert network_scenario([],directory,directory,{}, {'active_repeater_ids':[b]},now=0)[0]==[]
