#!/usr/bin/env python3
"""Selftest for verify_l3_cross_source.py on a synthetic eight-member package.

The fixture is internally consistent.  One clean case must pass; three
mutations (member bytes, concept status, dangling value mapping) must each be
detected by the check that owns that claim.  No KB, network or real product
bytes are used.
"""
import hashlib
import json
import shutil
import tempfile
from pathlib import Path

import verify_l3_cross_source as V

REAL_SCHEMA = Path('/var/tmp/pt_cache/PTS/runs/20261201_sennet_hubmap_l3_v2/layer3/schema.json')
FIXTURE = {
    'concepts_total': 2,
    'shared_upstream_concepts': 1,
    'single_source_concepts': 1,
    'decisions': {'PTS-000023': 2, 'PTS-000006': 1},
    'unit_annotations': 2,
    'unit_annotations_by_object': {'PTS-000023': 1, 'PTS-000006': 1},
    'value_rows': 1,
    'value_status': {'identical_literal': 1},
    'mappings': 1,
}


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_json(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=1, sort_keys=True) + '\n')


def write_jsonl(path, rows):
    Path(path).write_text('\n'.join(json.dumps(r, sort_keys=True) for r in rows) + '\n')


def build(root):
    root = Path(root)
    layer3 = root / 'layer3'
    layer3.mkdir(parents=True)
    (layer3 / 'SCHEMA.md').write_text('# fixture schema\n')
    shutil.copyfile(REAL_SCHEMA, layer3 / 'schema.json')
    shared = {'concept_row_id': 'l3:concept:1', 'concept_id': 'C1', 'code': '1', 'sab': 'S',
              'data_type': 'Nominal', 'presence': ['PTS-000023', 'PTS-000006'],
              'mapping_status': 'shared_exact_upstream_identifier', 'mapping_id': 'l3:map:1',
              'source_detail': {'PTS-000023': {'decision_count': 1},
                                'PTS-000006': {'decision_count': 1}},
              'formal_acceptance': False}
    single = {'concept_row_id': 'l3:concept:2', 'concept_id': 'C2', 'code': '2', 'sab': 'S',
              'data_type': 'Nominal', 'presence': ['PTS-000023'],
              'mapping_status': 'single_source_only', 'mapping_id': None,
              'source_detail': {'PTS-000023': {'decision_count': 1}},
              'formal_acceptance': False}
    write_jsonl(layer3 / 'concepts.jsonl', [shared, single])
    unit = {'annotation_id': 'l3:unit:1', 'source_object': 'PTS-000023', 'decision_id': 'd1',
            'record_rid': 'r1', 'entry_pointer': '/x/0', 'concept': {'concept_id': 'C1'},
            'unit_present': True, 'unit_raw': 'years', 'action': 'copy_declared_unit_no_conversion',
            'cross_source_mapping_applied': False, 'formal_acceptance': False}
    unit2 = dict(unit, annotation_id='l3:unit:2', source_object='PTS-000006', decision_id='d2')
    write_jsonl(layer3 / 'unit_annotations.jsonl', [unit, unit2])
    write_jsonl(layer3 / 'unmapped_concepts.jsonl', [
        {'concept_row_id': 'l3:concept:2', 'concept': {'concept_id': 'C2'},
         'present_in': ['PTS-000023'], 'reason': 'single source', 'formal_acceptance': False}])
    write_jsonl(layer3 / 'value_mappings.jsonl', [
        {'value_mapping_id': 'l3:value:1', 'concept': {'concept_id': 'C1'},
         'normalised_value': 'x', 'raw_variants_by_object': {'PTS-000023': ['x'], 'PTS-000006': ['x']},
         'present_in': ['PTS-000023', 'PTS-000006'], 'status': 'identical_literal',
         'formal_acceptance': False}])
    write_json(layer3 / 'vocabulary_mappings.json', {
        'schema': 'fixture/1',
        'status': 'candidate_cross_source_mappings_pending_cross_object_adjudication',
        'consumer_visible': False, 'formal_acceptance': False,
        'mappings': [{'concept': {'concept_id': 'C1'}}]})
    write_json(layer3 / 'unit_summary.json', {})
    outputs = {name: sha(layer3 / name) for name in V.MEMBERS}
    manifest = {
        'assessment_kind': 'cross_source_l3_organisation',
        'counts': dict(FIXTURE),
        'formal_acceptance': False,
        'consumer_visible': False,
        'knowledge_base_written': False,
        'new_object_id_issued': False,
        'object_ids': ['PTS-000023', 'PTS-000006'],
        'rule_version': 'fixture@v1',
        'outputs': outputs,
        'inputs': {'sennet': {'subsets': {}}, 'hubmap': {'layer2_product': 'pts/PTS-000006/L2/histology',
                                                         'manifest_sha256': '0' * 64}},
        'script': {},
    }
    write_json(root / 'build_manifest.json', manifest)
    return root


def main():
    cases = []
    with tempfile.TemporaryDirectory(prefix='l3-selftest-') as tmp:
        root = build(Path(tmp) / 'clean')
        clean = V.run_checks(root, FIXTURE)
        cases.append({'case': 'clean_passes', 'expected': True, 'actual': clean['ok']})

        bad = Path(tmp) / 'bad_member'
        shutil.copytree(root, bad)
        (bad / 'layer3/SCHEMA.md').write_text('# tampered\n')
        result = V.run_checks(bad, FIXTURE)
        cases.append({'case': 'member_bytes_detected', 'expected': False,
                      'actual': result['checks']['members']['ok']})

        bad = Path(tmp) / 'bad_status'
        shutil.copytree(root, bad)
        rows = [json.loads(x) for x in (bad / 'layer3/concepts.jsonl').read_text().splitlines()]
        rows[0]['mapping_status'] = 'single_source_only'
        write_jsonl(bad / 'layer3/concepts.jsonl', rows)
        manifest = json.loads((bad / 'build_manifest.json').read_text())
        manifest['outputs']['concepts.jsonl'] = sha(bad / 'layer3/concepts.jsonl')
        write_json(bad / 'build_manifest.json', manifest)
        result = V.run_checks(bad, FIXTURE)
        cases.append({'case': 'concept_status_detected', 'expected': False,
                      'actual': result['checks']['concepts']['ok']})

        bad = Path(tmp) / 'bad_reference'
        shutil.copytree(root, bad)
        rows = [json.loads(x) for x in (bad / 'layer3/value_mappings.jsonl').read_text().splitlines()]
        rows[0]['concept']['concept_id'] = 'C404'
        write_jsonl(bad / 'layer3/value_mappings.jsonl', rows)
        manifest = json.loads((bad / 'build_manifest.json').read_text())
        manifest['outputs']['value_mappings.jsonl'] = sha(bad / 'layer3/value_mappings.jsonl')
        write_json(bad / 'build_manifest.json', manifest)
        result = V.run_checks(bad, FIXTURE)
        cases.append({'case': 'dangling_mapping_detected', 'expected': False,
                      'actual': result['checks']['references']['ok']})

    passed = sum(1 for c in cases if c['actual'] == c['expected'])
    result = {'schema': 'ptkb/l3-cross-source-selftest/1', 'total': len(cases),
              'passed': passed, 'ok': passed == len(cases), 'cases': cases,
              'formal_acceptance': False}
    out = Path(__file__).resolve().parent / 'selftest_l3_cross_source_results.json'
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'passed': passed, 'total': len(cases)}))
    return 0 if result['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())