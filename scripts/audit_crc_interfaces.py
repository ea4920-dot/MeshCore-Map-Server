#!/usr/bin/env python3
"""Read-only static inventory of RF API and frontend contracts (stdlib only)."""
import ast
import json
import re
from pathlib import Path
from collections import Counter

ROOT = Path(__file__).resolve().parents[1]
FIELDS = re.compile(r'\b(?:propagation_model|basic_transmission_loss_db|assumptions|terrain_failure_reason|geometric_los|fresnel_status|minimum_fresnel_clearance_ratio|minimum_link_margin_db|[a-z_]*(?:unknown|unassessed|overlap|additional)[a-z_]*_area_m2|work_budget_exhausted|deadline_exhausted|terrain_work_remaining|per_path_limit_counts|engine_busy|RF_PROFILE|RF_CRC_[A-Z_]+)\b')
LABELS = re.compile(r'CRC.Covlib|P\.1812|Bullington|Fresnel|missing terrain|terrain unavailable|unassessed|line.of.sight|work budget|deadline|terrain.only', re.I)
URL = re.compile(r'/api/[\w/.-]+')

def audit(root):
    endpoints, references, errors, consumers = [], [], [], []
    files = sorted(root.glob('*.py')) + sorted(p for package in ('planning','rf','network','wardriving') for p in (root/package).glob('*.py'))
    for folder in ('static', 'templates'):
        files += sorted(p for p in (root/folder).rglob('*') if p.is_file() and p.suffix in ('.js','.html','.ts','.css'))
    for path in files:
        name = path.relative_to(root).as_posix()
        text = path.read_text(encoding='utf-8', errors='replace')
        if path.suffix == '.py':
            try:
                tree = ast.parse(text)
            except SyntaxError as exc:
                errors.append({'file':name,'line':exc.lineno,'error':exc.msg}); continue
            for node in ast.walk(tree):
                if not isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef)): continue
                for dec in node.decorator_list:
                    if not isinstance(dec,ast.Call) or not isinstance(dec.func,ast.Attribute) or dec.func.attr not in ('route','get','post','put','delete','patch') or not dec.args: continue
                    arg=dec.args[0]
                    if not isinstance(arg,ast.Constant) or not isinstance(arg.value,str) or not arg.value.startswith('/'): continue
                    methods=[dec.func.attr.upper()] if dec.func.attr!='route' else ['GET']
                    for kw in dec.keywords:
                        if kw.arg=='methods':
                            try: methods=ast.literal_eval(kw.value)
                            except (ValueError,TypeError): methods=['dynamic']
                    endpoints.append({'file':name,'line':dec.lineno,'path':arg.value,'methods':methods,'handler':node.name})
        for i,line in enumerate(text.splitlines(),1):
            fields=sorted(set(FIELDS.findall(line))); labels=sorted(set(LABELS.findall(line)))
            if fields or labels:
                references.append({'file':name,'line':i,'fields':fields,'labels':labels,'text':line.strip()[:400]})
            if path.suffix!='.py':
                for url in sorted(set(URL.findall(line))): consumers.append({'file':name,'line':i,'path_literal':url})
    counts=Counter(f for r in references for f in r['fields'])
    return {'summary':{'files_scanned':len(files),'route_declarations':len(endpoints),'frontend_url_references':len(consumers),'rf_reference_lines':len(references),'syntax_errors':len(errors)},'endpoints':endpoints,'frontend_api_references':consumers,'field_reference_counts':dict(sorted(counts.items())),'rf_references':references,'syntax_errors':errors,'limitations':['Static inventory only; dynamic routes and computed URLs may be missed.','References include comments, strings and historical root scripts; not proof of runtime use.','No endpoint execution or response schema validation.']}

if __name__=='__main__':
    report=audit(ROOT)
    out=ROOT/'crc-interface-audit.json'
    out.write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(report['summary'],indent=2)); print('Report:',out)
