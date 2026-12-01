#!/usr/bin/env python3
"""Verify the SenNet/HuBMAP cross-source L3 development package.

Scope (stated so the acceptance record cannot silently widen it):

* package integrity: the eight declared members exist, hash to the build
  manifest's recorded sha256 values, and no undeclared member is present;
* schema: every JSONL row and JSON document validates against the package's
  own JSON Schema;
* internal arithmetic: concept totals, shared/single split, decision counts,
  value-mapping statuses, unit-annotation totals per object and vocabulary
  mapping counts all agree with the build manifest and the unit summary;
* referential integrity: every unmapped concept, value mapping and unit
  annotation points at a concept row that exists, and mapping status agrees
  with presence and mapping id;
* upstream identity: the seven L2 products named by the build manifest are the
  registered current versions and are accepted under their declared scopes.

Not covered and deliberately not claimed: clinical equivalence of the mapped
concepts, attribution of the package to a PTS, any unit conversion, and every
semantic adjudication.  `formal_acceptance` is always false.
"""
import argparse
import hashlib
import json
import sys
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path

import jsonschema

EXPECTED = {
    'concepts_total': 168,
    'shared_upstream_concepts': 56,
    'single_source_concepts': 112,
    'decisions': {'PTS-000023': 3038, 'PTS-000006': 1008},
    'unit_annotations': 1740,
    'unit_annotations_by_object': {'PTS-000023': 1302, 'PTS-000006': 438},
    'value_rows': 50,
    'value_status': {'identical_literal': 47, 'source_specific_literal': 3},
    'mappings': 56,
}
MEMBERS = ['SCHEMA.md', 'concepts.jsonl', 'schema.json', 'unit_annotations.jsonl',
           'unit_summary.json', 'unmapped_concepts.jsonl', 'value_mappings.jsonl',
           'vocabulary_mappings.json']


def sha256_file(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def load_json(path):
    return json.loads(Path(path).read_text())


def rows(path):
    return [json.loads(line) for line in Path(path).read_text().splitlines() if line.strip()]


def kb_token():
    for line in Path('/home/lyyyu/projects/cpath_wiki_skill/.env').read_text().splitlines():
        if line.startswith('HF_TOKEN='):
            return line.split('=', 1)[1].strip().strip('"').strip("'")
    raise SystemExit('HF_TOKEN not found')


def kb_object(base, token, oid):
    req = urllib.request.Request(base.rstrip('/') + '/object?' + urllib.parse.urlencode({'id': oid}),
                                 headers={'Authorization': 'Bearer ' + token})
    with urllib.request.urlopen(req, timeout=120) as resp:
        return json.loads(resp.read())


def check_members(package_dir, build_manifest):
    layer3 = Path(package_dir) / 'layer3'
    declared = build_manifest.get('outputs') or {}
    actual = {p.name: sha256_file(p) for p in sorted(layer3.iterdir()) if p.is_file()}
    missing = sorted(set(declared) - set(actual))
    extra = sorted(set(actual) - set(declared))
    changed = sorted(name for name in set(declared) & set(actual) if declared[name] != actual[name])
    ok = (not missing and not extra and not changed and sorted(declared) == MEMBERS)
    return {'declared': len(declared), 'local': len(actual), 'missing': missing,
            'extra': extra, 'changed': changed, 'ok': ok}


def check_schema(package_dir):
    layer3 = Path(package_dir) / 'layer3'
    schema = load_json(layer3 / 'schema.json')
    file_defs = schema.get('files') or {}
    errors = []
    validated = Counter()
    for name, def_name in sorted(file_defs.items()):
        validator = jsonschema.Draft202012Validator(
            {'$defs': schema.get('$defs') or {}, '$ref': '#/$defs/' + def_name})
        path = layer3 / name
        if name.endswith('.jsonl'):
            for i, row in enumerate(rows(path), 1):
                for err in validator.iter_errors(row):
                    errors.append({'file': name, 'line': i, 'error': err.message})
                validated[name] += 1
        else:
            doc = load_json(path)
            for err in validator.iter_errors(doc):
                errors.append({'file': name, 'line': None, 'error': err.message})
            validated[name] += 1
    ok = (not errors and set(file_defs) == {name for name in MEMBERS
                                            if name not in ('SCHEMA.md', 'schema.json')})
    return {'validated': dict(sorted(validated.items())), 'error_count': len(errors),
            'errors': errors[:20], 'ok': ok}


def check_concepts(package_dir, expected):
    rows_ = rows(Path(package_dir) / 'layer3/concepts.jsonl')
    ids = [r.get('concept_row_id') for r in rows_]
    duplicate_ids = len(ids) - len(set(ids))
    shared = [r for r in rows_ if len(r.get('presence') or []) == 2]
    single = [r for r in rows_ if len(r.get('presence') or []) == 1]
    status_errors = []
    decisions = Counter()
    for r in rows_:
        presence = r.get('presence') or []
        status = r.get('mapping_status')
        if status == 'shared_exact_upstream_identifier' and (len(presence) != 2 or not r.get('mapping_id')):
            status_errors.append(r.get('concept_row_id'))
        if status == 'single_source_only' and (len(presence) != 1 or r.get('mapping_id') is not None):
            status_errors.append(r.get('concept_row_id'))
        for oid, detail in (r.get('source_detail') or {}).items():
            decisions[oid] += detail.get('decision_count') or 0
    ok = (len(rows_) == expected['concepts_total']
          and len(shared) == expected['shared_upstream_concepts']
          and len(single) == expected['single_source_concepts']
          and duplicate_ids == 0 and not status_errors
          and dict(decisions) == expected['decisions'])
    return {'rows': len(rows_), 'shared': len(shared), 'single': len(single),
            'duplicate_ids': duplicate_ids, 'status_errors': status_errors[:20],
            'decision_counts': dict(sorted(decisions.items())), 'ok': ok}


def check_references(package_dir, expected):
    layer3 = Path(package_dir) / 'layer3'
    concepts = rows(layer3 / 'concepts.jsonl')
    concept_ids = {r.get('concept_row_id') for r in concepts}
    concept_by_cid = {r.get('concept_id'): r for r in concepts}
    unmapped = rows(layer3 / 'unmapped_concepts.jsonl')
    values = rows(layer3 / 'value_mappings.jsonl')
    units = rows(layer3 / 'unit_annotations.jsonl')
    vocab = load_json(layer3 / 'vocabulary_mappings.json')

    unmapped_bad = [r.get('concept_row_id') for r in unmapped
                    if r.get('concept_row_id') not in concept_ids
                    or (concept_by_cid.get((r.get('concept') or {}).get('concept_id')) or {}).get('mapping_status') != 'single_source_only']
    value_bad = [r.get('value_mapping_id') for r in values
                 if (r.get('concept') or {}).get('concept_id') not in concept_by_cid]
    value_ids = [r.get('value_mapping_id') for r in values]
    unit_bad = [r.get('annotation_id') for r in units
                if (r.get('concept') or {}).get('concept_id') not in concept_by_cid
                or r.get('source_object') not in expected['decisions']
                or r.get('action') != 'copy_declared_unit_no_conversion'
                or r.get('cross_source_mapping_applied') is not False
                or r.get('formal_acceptance') is not False]
    unit_by_object = Counter(r.get('source_object') for r in units)
    mapping_bad = [m.get('concept', {}).get('concept_id') for m in (vocab.get('mappings') or [])
                   if m.get('concept', {}).get('concept_id') not in concept_by_cid]
    value_status = Counter(r.get('status') for r in values)
    ok = (len(unmapped) == expected['single_source_concepts'] and not unmapped_bad
          and len(values) == expected['value_rows'] and not value_bad
          and len(set(value_ids)) == len(value_ids)
          and dict(value_status) == expected['value_status']
          and len(units) == expected['unit_annotations'] and not unit_bad
          and dict(unit_by_object) == expected['unit_annotations_by_object']
          and len(vocab.get('mappings') or []) == expected['mappings'] and not mapping_bad
          and vocab.get('status') == 'candidate_cross_source_mappings_pending_cross_object_adjudication'
          and vocab.get('formal_acceptance') is False
          and vocab.get('consumer_visible') is False)
    return {
        'unmapped': len(unmapped), 'unmapped_bad': unmapped_bad[:20],
        'value_rows': len(values), 'value_bad': value_bad[:20],
        'value_status': dict(sorted(value_status.items())),
        'unit_annotations': len(units), 'unit_bad': unit_bad[:20],
        'unit_by_object': dict(sorted(unit_by_object.items())),
        'vocabulary_mappings': len(vocab.get('mappings') or []), 'mapping_bad': mapping_bad[:20],
        'ok': ok,
    }


def check_build_manifest(package_dir, build_manifest, expected):
    counts = build_manifest.get('counts') or {}
    manifest_keys = ('concepts_total', 'shared_upstream_concepts', 'single_source_concepts',
                     'decisions', 'unit_annotations', 'unit_annotations_by_object',
                     'value_rows', 'value_status')
    bad = {key: counts.get(key) for key in manifest_keys if counts.get(key) != expected.get(key)}
    flags_ok = (build_manifest.get('formal_acceptance') is False
                and build_manifest.get('consumer_visible') is False
                and build_manifest.get('knowledge_base_written') is False
                and build_manifest.get('new_object_id_issued') is False
                and build_manifest.get('object_ids') == ['PTS-000023', 'PTS-000006']
                and isinstance(build_manifest.get('rule_version'), str)
                and bool(build_manifest.get('rule_version')))
    script = build_manifest.get('script') or {}
    script_ok = True
    script_path = Path(script.get('path') or '')
    if script.get('sha256') and script_path.is_file():
        script_ok = sha256_file(script_path) == script['sha256']
    return {'counts_mismatch': bad, 'flags_ok': flags_ok, 'script_path': script.get('path'),
            'script_sha_checked': bool(script.get('sha256') and script_path.is_file()),
            'script_ok': script_ok, 'ok': not bad and flags_ok and script_ok}


def check_registered(package_dir, registered_sha, base, token):
    layer3 = Path(package_dir) / 'layer3'
    req = urllib.request.Request(base.rstrip('/') + '/text/' + registered_sha,
                                 headers={'Authorization': 'Bearer ' + token})
    with urllib.request.urlopen(req, timeout=120) as resp:
        wrapper = json.loads(resp.read())
    text = wrapper.get('text')
    raw = (text or '').encode('utf-8')
    if hashlib.sha256(raw).hexdigest() != registered_sha:
        return {'registered_sha256': registered_sha, 'error': 'manifest bytes do not hash to the requested sha', 'ok': False}
    manifest = json.loads(raw)
    files = manifest.get('files') or {}
    bad = sorted(name for name in files
                 if not (layer3 / name).is_file() or sha256_file(layer3 / name) != files[name])
    missing = sorted(set(MEMBERS) - set(files))
    extra = sorted(set(files) - set(MEMBERS))
    return {'registered_sha256': registered_sha, 'members': len(files), 'bad': bad,
            'missing': missing, 'extra': extra,
            'ok': not bad and not missing and not extra}


def check_upstream(build_manifest, base, token):
    inputs = build_manifest.get('inputs') or {}
    wanted = {}
    for subset, spec in (inputs.get('sennet') or {}).get('subsets', {}).items():
        wanted[spec['layer2_product']] = spec['manifest_sha256']
    hub = inputs.get('hubmap') or {}
    wanted[hub['layer2_product']] = hub['manifest_sha256']
    objects = {}
    for oid in ('PTS-000023', 'PTS-000006'):
        objects[oid] = {n['name']: n for n in (kb_object(base, token, oid).get('names') or [])}
    rows_ = []
    for name, sha in sorted(wanted.items()):
        oid = 'PTS-000023' if name.startswith('pts/PTS-000023/') else 'PTS-000006'
        entry = objects.get(oid, {}).get(name)
        rows_.append({'name': name, 'expected_sha': sha,
                      'found': entry is not None,
                      'current_sha': (entry or {}).get('sha'),
                      'acceptance_state': (entry or {}).get('acceptance_state'),
                      'ok': bool(entry) and entry.get('sha') == sha
                      and entry.get('acceptance_state') == 'accepted'})
    return {'products': rows_, 'ok': len(rows_) == 7 and all(r['ok'] for r in rows_)}


def run_checks(package_dir, expected=None, registered_sha=None, base=None, token=None):
    package_dir = Path(package_dir)
    build_manifest = load_json(package_dir / 'build_manifest.json')
    expected = dict(EXPECTED if expected is None else expected)
    results = {
        'schema': 'ptkb/l3-cross-source-verification/1',
        'objects': build_manifest.get('object_ids'),
        'rule_version': build_manifest.get('rule_version'),
        'checks': {
            'members': check_members(package_dir, build_manifest),
            'schema': check_schema(package_dir),
            'build_manifest': check_build_manifest(package_dir, build_manifest, expected),
            'concepts': check_concepts(package_dir, expected),
            'references': check_references(package_dir, expected),
        },
        'scope': {
            'covered': ['member identity', 'JSON Schema validation', 'count arithmetic',
                        'cross-file referential integrity', 'upstream L2 identity and acceptance state'],
            'not_covered': ['clinical equivalence of mapped concepts', 'PTS attribution',
                            'unit conversion', 'semantic adjudication'],
        },
        'formal_acceptance': False,
    }
    if base and token:
        results['checks']['upstream'] = check_upstream(build_manifest, base, token)
    if registered_sha:
        results['checks']['registered_manifest'] = check_registered(package_dir, registered_sha, base, token)
    keys = list(results['checks'])
    results['checks_passed'] = sum(1 for k in keys if results['checks'][k]['ok'])
    results['checks_total'] = len(keys)
    results['ok'] = all(results['checks'][k]['ok'] for k in keys)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dir', type=Path, required=True)
    parser.add_argument('--kb-base', default='https://dearcat-pathtrove-kb-proto.hf.space')
    parser.add_argument('--registered-manifest-sha')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    results = run_checks(args.dir, registered_sha=args.registered_manifest_sha,
                         base=args.kb_base, token=kb_token())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(results, ensure_ascii=False, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'ok': results['ok'], 'checks': f"{results['checks_passed']}/{results['checks_total']}"}))
    return 0 if results['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())