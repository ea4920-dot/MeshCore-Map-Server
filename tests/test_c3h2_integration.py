from stage_c3_backhaul_integration import join_directory_keys, summarize_selected_paths


def test_ambiguous_positions_never_gain_identity():
    directory = [{'public_key':'aa','lat':51.5,'lon':-1.7}, {'public_key':'bb','lat':51.5,'lon':-1.7}]
    paths = join_directory_keys([{'lat':51.5,'lon':-1.7,'status':'terrain_clear'}], directory)
    assert paths[0]['public_key'] is None
    assert paths[0]['identity_resolution'] == 'ambiguous_coordinate'


def test_separate_terrain_and_historical_evidence():
    directory = [{'public_key':'aa','name':'A','lat':51.5,'lon':-1.7}]
    observed = {'repeaters':[{'public_key':'aa','unique_last_hop_observations':3,'survey_sessions':2}]}
    plan = {'area':{'south':51.4,'north':51.6,'west':-1.9,'east':-1.6},
            'candidate_height_m':8,'existing_height_m':10,'max_radius_km':15,
            'radio_frequency_mhz':869,'fresnel_clearance_fraction':0.6,'rf_configuration':None}
    def fake(candidate, request):
        assert request['candidate'] == candidate
        return {'connections':[{'lat':51.5,'lon':-1.7,'status':'terrain_clear',
                'fresnel_status':'unassessed','rf_diagnostics':{'status':'unavailable'}}]}
    result = summarize_selected_paths([{'id':'site-1','lat':51.55,'lon':-1.75}], directory, observed, plan, fake)
    site = result['sites'][0]
    path = site['paths'][0]
    assert site['backhaul_state'] == 'unknown_unverified'
    assert path['terrain_path_plausible']
    assert path['repeater_evidence_tier'] == 'repeated_probabilistic_last_hop_evidence'
    assert path['rf_diagnostics']['status'] == 'unavailable'
    assert not path['candidate_backhaul_verified'] and not path['rf_link_verified']


def test_limit_enforced():
    try:
        summarize_selected_paths([{'id':str(i)} for i in range(6)], [], {'repeaters':[]}, {}, lambda *_: {})
    except ValueError:
        pass
    else:
        assert False
