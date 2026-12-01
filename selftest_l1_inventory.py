#!/usr/bin/env python3
"""Selftest for verify_l1_inventory.py on a synthetic seven-member inventory.

The fixture is internally consistent.  One clean case must pass; three
mutations (settlement outcome, member bytes, summary counter) must each be
detected by the check that owns that claim.  No KB, network or real product
bytes are used.
"""
import hashlib
import json
import shutil
import tempfile
from pathlib import Path

import verify_l1_inventory as V

SHA = hashlib.sha256(b'x').hexdigest()
MEMBERS = V.REQUIRED_MEMBERS
FIXTURE_FIXED = {'biological_data_payloads_downloaded': 0, 'formal_acceptance': False,
                 'datasets': 2, 'indexed_file_records': 2, 'explicit_samples': 1,
                 'explicit_sources': 1, 'expected_observations': 9}


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_json(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=1, sort_keys=True) + '\n')


def build(root):
    root = Path(root)
    root.mkdir(parents=True)
    summary = {
        'biological_data_payloads_downloaded': 0,
        'datasets': 2,
        'expected_observations': 9,
        'explicit_samples': 1,
        'explicit_sources': 1,
        'formal_acceptance': False,
        'indexed_file_records': 2,
        'portal_embedded_file_observations': 3,
        'portal_field_states': {'empty_array': 1, 'missing': 0, 'nonempty_array': 1},
        'portal_path_size_disagreements': 0,
        'portal_paths_also_present_in_index': 1,
        'root_dataset_categories': {'primary': 2},
        'root_declared_access_levels': {'public': 2},
        'sample_category_counts': {'Block': 1},
        'settled_observations': 9,
        'settlement_outcomes': {'file_address_and_metadata_recorded': 5,
                                'metadata_stored_in_original_response': 4},
        'source_type_counts': {'Human': 1},
        'unique_clt_manifest_lines': 2,
    }
    write_json(root / 'summary.json', summary)

    def page(total):
        return {'page': 0, 'items': total, 'total': total, 'relation': 'eq', 'http_status': 200,
                'issues': [], 'duplicates_within_page': 0, 'first_sort': ['a'], 'last_sort': ['b'],
                'search_after': None}

    roles = {}
    for role, total in (('datasets', 2), ('files', 2), ('samples', 1), ('sources', 1)):
        roles[role] = {'distinct_stable_ids': total, 'duplicates_across_pages': 0,
                       'exact_total_on_every_page': True, 'items_sum': total, 'page_rows': [page(total)]}
    roles['end-observation'] = {'distinct_stable_ids': 0, 'duplicates_across_pages': 2,
                                'items_sum': 2, 'page_rows': [page(2)]}
    write_json(root / 'pagination_audit.json', {'failures': [], 'roles': roles, 'status': 'passed'})

    p3 = [
        {'item_kind': 'dataset', 'request_id': 'datasets-page-0000', 'source_pointer': '/hits/hits/0/_source',
         'source_sha256': SHA, 'upstream_id': 'd1'},
        {'item_kind': 'dataset', 'request_id': 'datasets-page-0000', 'source_pointer': '/hits/hits/1/_source',
         'source_sha256': SHA, 'upstream_id': 'd2'},
        {'item_kind': 'source', 'request_id': 'sources-page-0000', 'source_pointer': '/hits/hits/0/_source',
         'source_sha256': SHA, 'upstream_id': 's1'},
        {'item_kind': 'sample', 'request_id': 'samples-page-0000', 'source_pointer': '/hits/hits/0/_source',
         'source_sha256': SHA, 'upstream_id': 'x1'},
        {'item_kind': 'file_reference', 'interface': 'independent_file_index', 'dataset_uuid': 'd1',
         'rel_path': 'a.txt', 'request_id': 'files-page-0000', 'source_pointer': '/hits/hits/0/_source',
         'source_sha256': SHA, 'upstream_file_uuid': 'u1'},
        {'item_kind': 'file_reference', 'interface': 'independent_file_index', 'dataset_uuid': 'd1',
         'rel_path': 'b.txt', 'request_id': 'files-page-0000', 'source_pointer': '/hits/hits/1/_source',
         'source_sha256': SHA, 'upstream_file_uuid': 'u2'},
        {'item_kind': 'file_reference', 'interface': 'portal_embedded_files', 'dataset_uuid': 'd1',
         'rel_path': 'a.txt', 'request_id': 'datasets-page-0000', 'source_pointer': '/hits/hits/0/_source/files/0',
         'source_sha256': SHA, 'upstream_file_uuid': None},
        {'item_kind': 'file_reference', 'interface': 'portal_embedded_files', 'dataset_uuid': 'd1',
         'rel_path': 'b.txt', 'request_id': 'datasets-page-0000', 'source_pointer': '/hits/hits/0/_source/files/1',
         'source_sha256': SHA, 'upstream_file_uuid': None},
        {'item_kind': 'file_reference', 'interface': 'portal_embedded_files', 'dataset_uuid': 'd2',
         'rel_path': 'c.txt', 'request_id': 'datasets-page-0000', 'source_pointer': '/hits/hits/1/_source/files/0',
         'source_sha256': SHA, 'upstream_file_uuid': None},
    ]
    with (root / 'p3_expected_items.jsonl').open('w') as out:
        for row in p3:
            out.write(json.dumps(row, sort_keys=True) + '\n')
    with (root / 'p5_settlement.jsonl').open('w') as out:
        for row in p3:
            m = dict(row)
            m['outcome'] = ('file_address_and_metadata_recorded'
                            if row['item_kind'] == 'file_reference'
                            else 'metadata_stored_in_original_response')
            m['biological_payload_downloaded'] = False
            m['address_errors'] = []
            out.write(json.dumps(m, sort_keys=True) + '\n')

    (root / 'download_manifest.txt').write_text('SNT1.AAA.1 /a.txt\nSNT1.AAA.1 /b.txt\n')
    lines = [('d1', 'SNT1.AAA.1 /a.txt', 'public'), ('d1', 'SNT1.AAA.1 /b.txt', 'protected'),
             ('d1', 'SNT1.AAA.1 /a.txt', None), ('d1', 'SNT1.AAA.1 /b.txt', None),
             ('d2', 'SNT1.AAA.1 /a.txt', None)]
    with (root / 'file_address_observations.jsonl').open('w') as out:
        for dataset, line, level in lines:
            out.write(json.dumps({'dataset_uuid': dataset, 'clt_manifest_line': line,
                                  'declared_access_level': level, 'address_errors': []},
                                 sort_keys=True) + '\n')
    write_json(root / 'file_interface_differences.json', [
        {'dataset_uuid': 'd1', 'rel_path': 'b.txt', 'cause': 'not_judged',
         'declared_size_disagreement': False, 'indexed_same_path_records': 0},
        {'dataset_uuid': 'd2', 'rel_path': 'c.txt', 'cause': 'not_judged',
         'declared_size_disagreement': False, 'indexed_same_path_records': 0},
    ])

    manifest = {'manifest': 'ptkb/1',
                'files': {name: sha(root / name) for name in MEMBERS}}
    (root.parent / 'manifest.json').write_text(json.dumps(manifest, sort_keys=True) + '\n')
    ingest = [{'path': name, 'bytes': (root / name).stat().st_size,
               'sha256': sha(root / name)} for name in MEMBERS]
    (root.parent / 'ingest_hashes.json').write_text(json.dumps(ingest) + '\n')
    return root, manifest, {row['path']: row for row in ingest}


def main():
    cases = []
    with tempfile.TemporaryDirectory(prefix='l1-inv-selftest-') as tmp:
        root, manifest, ingest = build(Path(tmp) / 'clean')
        clean = V.run_checks(root, manifest, ingest, FIXTURE_FIXED)
        cases.append({'case': 'clean_passes', 'expected': True, 'actual': clean['ok']})

        bad = Path(tmp) / 'bad_outcome'
        shutil.copytree(root, bad)
        lines = (bad / 'p5_settlement.jsonl').read_text().splitlines()
        row = json.loads(lines[0])
        row['outcome'] = 'file_address_and_metadata_recorded'
        lines[0] = json.dumps(row, sort_keys=True)
        (bad / 'p5_settlement.jsonl').write_text('\n'.join(lines) + '\n')
        result = V.run_checks(bad, manifest, ingest, FIXTURE_FIXED)
        cases.append({'case': 'settlement_outcome_detected', 'expected': False,
                      'actual': result['checks']['rows']['ok']})

        bad = Path(tmp) / 'bad_member'
        shutil.copytree(root, bad)
        (bad / 'summary.json').write_text((bad / 'summary.json').read_text() + '\n')
        result = V.run_checks(bad, manifest, ingest, FIXTURE_FIXED)
        cases.append({'case': 'member_bytes_detected', 'expected': False,
                      'actual': result['checks']['members']['ok']})

        bad = Path(tmp) / 'bad_summary'
        shutil.copytree(root, bad)
        summary = json.loads((bad / 'summary.json').read_text())
        summary['datasets'] = 3
        write_json(bad / 'summary.json', summary)
        bad_manifest = {'manifest': 'ptkb/1', 'files': {name: sha(bad / name) for name in MEMBERS}}
        bad_ingest = {row['path']: row for row in
                      [{'path': n, 'bytes': (bad / n).stat().st_size, 'sha256': sha(bad / n)}
                       for n in MEMBERS]}
        result = V.run_checks(bad, bad_manifest, bad_ingest, FIXTURE_FIXED)
        cases.append({'case': 'summary_counter_detected', 'expected': False,
                      'actual': result['checks']['summary']['ok']})

    passed = sum(1 for case in cases if case['actual'] == case['expected'])
    result = {'schema': 'ptkb/l1-inventory-selftest/1', 'total': len(cases), 'passed': passed,
              'ok': passed == len(cases), 'cases': cases, 'formal_acceptance': False}
    out = Path(__file__).resolve().parent / 'selftest_l1_inventory_results.json'
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'passed': passed, 'total': len(cases)}))
    return 0 if result['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())