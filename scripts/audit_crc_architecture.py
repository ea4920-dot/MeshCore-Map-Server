#!/usr/bin/env python3
"""Read-only static inventory for CRC migration; not a dead-code proof."""
import argparse
import ast
import json
import re
from pathlib import Path
from audit_runtime_dependencies import audit

ROOT = Path(__file__).resolve().parents[1]
PATTERNS = {
    'native_crc': r'\b(?:FullCRC|native_point_profile|prepare_native_area|site_cached_coverage_loss|native_site_scope|native_assessment_scope|native_area_request_scope)\b',
    'legacy_crc': r'\b(?:crc_propagation|crc1812)\b',
    'terrain': r'\b(?:rasterio|terrain_window_sampler|_los_analysis|DEM_DATA_DIR|RF_CRC_TERRAIN_DIR)\b',
    'rust': r'\b(?:rust|meshcore_rf_native|RF_NUMERIC_ENGINE|RF_NATIVE_GEOMETRY|RF_GEOMETRY_SIMD)\b',
    'resources': r'\b(?:flock|ContextVar|_TerrainWorkBudget|create_terrain_work_budget|site_work_budget|deadline|MAX_NATIVE_SITE_WORK_UNITS)\b',
}

def inventory(root):
    runtime = audit(root)
    shipped = set(runtime['runtime_modules'])
    flags, references, errors = {}, {}, []
    paths = sorted(root.glob('*.py')) + sorted(p for package in ('planning','rf','network','wardriving') for p in (root/package).glob('*.py')) + sorted((root/'scripts').glob('*.py')) + sorted((root/'scripts').glob('*.sh')) + [root/'Dockerfile', root/'.env.example', root/'README.md']
    for path in paths:
        if not path.is_file():
            continue
        name = str(path.relative_to(root))
        scope = 'runtime' if '.'.join(path.relative_to(root).with_suffix('').parts) in shipped else 'other'
        source = path.read_text(encoding='utf-8')
        if path.suffix == '.py':
            try:
                ast.parse(source)
            except SyntaxError as exc:
                errors.append({'file': name, 'error': str(exc)})
        for n, line in enumerate(source.splitlines(), 1):
            entry = {'file': name, 'line': n, 'scope': scope, 'text': line.strip()[:240]}
            for flag in sorted(set(re.findall(r'\bRF_[A-Z0-9_]+\b', line))):
                flags.setdefault(flag, []).append(entry)
            for group, pattern in PATTERNS.items():
                if re.search(pattern, line):
                    references.setdefault(group, []).append(entry)
    return {'runtime': runtime, 'flags': flags, 'references': references, 'syntax_errors': errors,
            'limitations': ['Static textual references include comments and may miss dynamic calls.', 'Other scope includes scripts and configuration; it does not mean unused.', 'No deletion or runtime resource measurement is performed.']}

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=Path('crc-architecture-audit.json'))
    args = parser.parse_args()
    result = inventory(ROOT)
    args.output.write_text(json.dumps(result, indent=2)+'\n', encoding='utf-8')
    print('Runtime modules:', len(result['runtime']['runtime_modules']))
    print('RF flags:', len(result['flags']))
    for group, rows in result['references'].items():
        print(group, ':', len(rows), 'references;', sum(r['scope']=='runtime' for r in rows), 'runtime references')
    print('Missing Docker modules:', result['runtime']['missing_docker_modules'])
    print('Extra Docker modules:', result['runtime']['non_runtime_docker_modules'])
    print('Syntax errors:', len(result['syntax_errors']))
    print('Report:', args.output)
    return int(bool(result['syntax_errors'] or result['runtime']['missing_docker_modules'] or result['runtime']['non_runtime_docker_modules']))

if __name__ == '__main__':
    raise SystemExit(main())
