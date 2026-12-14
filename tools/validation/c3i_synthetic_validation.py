"""C3-I: isolated synthetic route-evidence fixture and transparent backhaul report.

Never modifies the source database, production settings, or live endpoints.
"""
import argparse
from collections import Counter
from pathlib import Path
import json
import sqlite3

PROFILE = dict(transmit_power_dbm=14.0, antenna_gain_dbi=2.0,
               system_loss_db=1.5, receiver_sensitivity_dbm=-125.0)


def route_payload(public_key):
    """Valid version-0 flood packet with one 3-byte route hash and dummy payload."""
    return (bytes([1, 0x80 | 1]) + bytes.fromhex(public_key[:6]) + b'\x01').hex()


def prepare_fixture(source, destination, config, output_config):
    source, destination, output_config = map(Path, (source, destination, output_config))
    if not source.is_file():
        raise FileNotFoundError(source)
    if destination.exists() or output_config.exists():
        raise FileExistsError('Refusing to overwrite synthetic fixture or configuration')
    destination.parent.mkdir(parents=True, exist_ok=True)
    output_config.parent.mkdir(parents=True, exist_ok=True)
    src = sqlite3.connect(f'file:{source.resolve()}?mode=ro', uri=True)
    dst = sqlite3.connect(destination)
    try:
        src.backup(dst)
        keys = [row[0] for row in dst.execute('SELECT public_key FROM repeaters ORDER BY public_key')]
        if len(keys) != 3 or len(set(k[:6].lower() for k in keys)) != 3:
            raise ValueError('Expected three synthetic repeaters with distinct 3-byte hash prefixes')
        # Repeated evidence for central (3 sessions), limited for west (one observation),
        # and directory-only east. No extra packet rows or fabricated measurements.
        central, west = keys[1], keys[0]
        sessions = [r[0] for r in dst.execute('SELECT id FROM sessions ORDER BY id')]
        if len(sessions) < 3:
            raise ValueError('Expected at least three synthetic survey sessions')
        for sid in sessions[:3]:
            row = dst.execute('SELECT id FROM observations WHERE kind=? AND session_id=? ORDER BY id LIMIT 1', ('packet', sid)).fetchone()
            if row is None:
                raise ValueError('No synthetic packet row in session')
            dst.execute('UPDATE observations SET payload_hex=? WHERE id=?', (route_payload(central), row[0]))
        row = dst.execute('SELECT id FROM observations WHERE kind=? AND session_id=? ORDER BY id LIMIT 1 OFFSET 1', ('packet', sessions[0])).fetchone()
        if row is None:
            raise ValueError('Insufficient synthetic packet rows')
        dst.execute('UPDATE observations SET payload_hex=? WHERE id=?', (route_payload(west), row[0]))
        dst.commit()
        settings = json.loads(Path(config).read_text(encoding='utf-8'))
        settings['planning']['rf_configuration'] = {
            'frequency_mhz': 869.0,
            'candidate': dict(PROFILE),
            'existing_repeaters': {key: dict(PROFILE) for key in keys},
        }
        output_config.write_text(json.dumps(settings, indent=2), encoding='utf-8')
    except Exception:
        dst.close()
        destination.unlink(missing_ok=True)
        raise
    finally:
        src.close()
        try: dst.close()
        except Exception: pass
    return keys


def summarize(report):
    """Report each condition separately; never claim live connectivity."""
    summary = {}
    for arm_name, arm in report['comparison'].items():
        sites = []
        for site in arm['sites']:
            tiers = Counter(p['repeater_evidence_tier'] for p in site['paths'])
            terrain_clear = sum(p['terrain_status'] == 'terrain_clear' for p in site['paths'])
            fresnel_ok = sum(p['terrain_status'] == 'terrain_clear' and
                             p['fresnel_status'] == 'sufficient_fresnel_clearance' for p in site['paths'])
            rf_available = sum(p.get('rf_diagnostics', {}).get('status') == 'available' for p in site['paths'])
            sites.append(dict(id=site['id'], terrain_clear=terrain_clear,
                              fresnel_sufficient=fresnel_ok, rf_calculated=rf_available,
                              evidence_tiers=dict(tiers), verified_connections=0,
                              backhaul_state='unknown_unverified'))
        summary[arm_name] = sites
    return {'scenario':'SYNTHETIC_ONLY_NOT_FIELD_VERIFIED', 'comparison':summary}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=Path('synthetic_wardrive/data/wardriver.sqlite'))
    parser.add_argument('--database', type=Path, default=Path('synthetic_wardrive/c3i/wardriver.sqlite'))
    parser.add_argument('--input', type=Path, default=Path('c27-request.json'))
    parser.add_argument('--config-output', type=Path, default=Path('synthetic_wardrive/c3i-request.json'))
    parser.add_argument('--results', type=Path, default=Path('c3g-results.json'))
    parser.add_argument('--dem-dir', type=Path, default=Path('data/dem'))
    parser.add_argument('--output', type=Path, default=Path('synthetic_wardrive/c3i-results.json'))
    args = parser.parse_args()
    keys = prepare_fixture(args.source, args.database, args.input, args.config_output)
    import os
    from benchmark_c3h2 import run
    os.environ['DEM_DATA_DIR'] = str(args.dem_dir.resolve())
    report = run(json.loads(args.results.read_text()), json.loads(args.config_output.read_text()), args.database)
    args.output.write_text(json.dumps({'raw':report,'summary':summarize(report)}, indent=2))
    print('Synthetic repeater keys:', len(keys))
    print('Observed evidence:', report['observed_evidence'])
    for name, sites in summarize(report)['comparison'].items():
        print(name, ':', len(sites), 'sites;', sum(s['fresnel_sufficient'] for s in sites), 'Fresnel-sufficient paths;', sum(s['rf_calculated'] for s in sites), 'RF calculations')
    print('Saved:', args.output)

if __name__ == '__main__':
    main()
