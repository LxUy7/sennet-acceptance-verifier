#!/usr/bin/env python3
"""Verify the registered SenNet L1 inventory product without importing its builder.

Scope (stated so the acceptance record cannot silently widen it):

* storage identity: the seven local members match both the registered manifest
  (fetched read-only from the KB) and the ingest hash list; no extra or missing
  top-level member;
* pagination audit: every search-after chain has an exact total, no duplicate
  items, and the per-role totals agree with the summary;
* inventory arithmetic: the summary counters decompose exactly into the p3
  expected-item rows, the p5 settlement rows, the CLT download manifest, the
  address observation rows and the file-interface difference rows;
* row completeness: every expected item has exactly one settlement row with the
  outcome implied by its kind, and every address observation has no address
  errors.

Not covered and deliberately not claimed: whether the declared addresses or
sizes are true, whether any transfer works, license or access authorization,
and every semantic judgment.  `formal_acceptance` is always false.
"""
import argparse
import hashlib
import json
import re
import sys
import urllib.request
from collections import Counter
from pathlib import Path

REQUIRED_MEMBERS = [
    'download_manifest.txt',
    'file_address_observations.jsonl',
    'file_interface_differences.json',
    'p3_expected_items.jsonl',
    'p5_settlement.jsonl',
    'pagination_audit.json',
    'summary.json',
]
MANIFEST_SCHEMA = 'ptkb/1'
FIXED_COUNTS = {
    'biological_data_payloads_downloaded': 0,
    'formal_acceptance': False,
    'datasets': 9198,
    'indexed_file_records': 266466,
    'explicit_samples': 8369,
    'explicit_sources': 1232,
    'expected_observations': 1283194,
}
HEX64 = re.compile(r'[0-9a-f]{64}')
CLT_LINE = re.compile(r'^\S+ /\S')


def sha256_file(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def load_json(path):
    return json.loads(Path(path).read_bytes())


def dkey(*parts):
    return hashlib.blake2b(('|'.join(str(p) for p in parts)).encode(), digest_size=16).digest()


def parse_manifest(raw, sha):
    if hashlib.sha256(raw).hexdigest() != sha:
        raise ValueError('manifest bytes sha does not match the requested address')
    manifest = json.loads(raw)
    if manifest.get('manifest') != MANIFEST_SCHEMA or not isinstance(manifest.get('files'), dict):
        raise ValueError('registered manifest is not a %s manifest' % MANIFEST_SCHEMA)
    return manifest


def fetch_registered_manifest(base, token, sha):
    req = urllib.request.Request(base.rstrip('/') + '/text/' + sha,
                                 headers={'Authorization': 'Bearer ' + token})
    with urllib.request.urlopen(req, timeout=120) as resp:
        body = resp.read()
    wrapper = json.loads(body)
    text = wrapper.get('text')
    if not isinstance(text, str):
        raise ValueError('/text did not return manifest text')
    raw = text.encode('utf-8')
    return parse_manifest(raw, sha), hashlib.sha256(raw).hexdigest()


def check_members(product_dir, manifest, ingest_hashes):
    actual = {p.name: (p.stat().st_size, sha256_file(p)) for p in sorted(Path(product_dir).iterdir()) if p.is_file()}
    files = manifest['files']
    registered = {name: {'sha256': sha, 'bytes': ingest_hashes.get(name, {}).get('bytes')} for name, sha in files.items()}
    missing = sorted(set(files) - set(actual))
    extra = sorted(set(actual) - set(files))
    changed = sorted(name for name in set(files) & set(actual) if files[name] != actual[name][1])
    ingest_changed = sorted(name for name in set(files) & set(ingest_hashes)
                            if ingest_hashes[name].get('sha256') != files[name]
                            or ingest_hashes[name].get('bytes') != actual.get(name, (None,))[0])
    ingest_missing = sorted(set(REQUIRED_MEMBERS) - set(ingest_hashes))
    ok = (not missing and not extra and not changed and not ingest_changed and not ingest_missing
          and sorted(files) == REQUIRED_MEMBERS and len(REQUIRED_MEMBERS) == len(actual))
    return {
        'product_dir': str(product_dir),
        'registered_members': len(files),
        'local_members': len(actual),
        'required_members': REQUIRED_MEMBERS,
        'missing': missing,
        'extra': extra,
        'changed': changed,
        'ingest_hash_missing': ingest_missing,
        'ingest_hash_changed': ingest_changed,
        'members': registered,
        'ok': ok,
    }


def check_pagination(audit, summary):
    roles = audit.get('roles') or {}
    rows = {}
    ok = audit.get('failures') == []
    for role in ('datasets', 'files', 'samples', 'sources'):
        info = roles.get(role) or {}
        pages = info.get('page_rows') or []
        chain_ok = True
        max_items = max((page.get('items') or 0) for page in pages) if pages else 0
        for i, page in enumerate(pages):
            if page.get('issues') or page.get('http_status') != 200:
                chain_ok = False
            if page.get('duplicates_within_page'):
                chain_ok = False
            if i != len(pages) - 1 and page.get('items') != max_items:
                chain_ok = False
            if i == len(pages) - 1 and not (0 < (page.get('items') or 0) <= max_items):
                chain_ok = False
            if i:
                prev = pages[i - 1]
                if page.get('search_after') != prev.get('last_sort'):
                    chain_ok = False
                cur_first = page.get('first_sort') or []
                prev_last = prev.get('last_sort') or []
                if cur_first and prev_last and not (prev_last[-1] < cur_first[0]):
                    chain_ok = False
            if page.get('relation') != 'eq':
                chain_ok = False
        totals = {page.get('total') for page in pages}
        one_total = len(totals) == 1
        exact = info.get('exact_total_on_every_page') is True
        expected = summary.get(role if role != 'files' else 'indexed_file_records')
        if role == 'files':
            expected = summary.get('indexed_file_records')
        elif role == 'datasets':
            expected = summary.get('datasets')
        elif role == 'samples':
            expected = summary.get('explicit_samples')
        elif role == 'sources':
            expected = summary.get('explicit_sources')
        role_ok = (chain_ok and one_total and exact and info.get('duplicates_across_pages') == 0
                   and info.get('distinct_stable_ids') == info.get('items_sum') == expected
                   and (totals == {expected}))
        rows[role] = {
            'pages': len(pages),
            'items_sum': info.get('items_sum'),
            'distinct_stable_ids': info.get('distinct_stable_ids'),
            'duplicates_across_pages': info.get('duplicates_across_pages'),
            'exact_total_on_every_page': exact,
            'single_total': one_total,
            'chain_ok': chain_ok,
            'summary_value': expected,
            'ok': role_ok,
        }
        ok = ok and role_ok
    control = roles.get('end-observation') or {}
    control_ok = control.get('duplicates_across_pages') == control.get('items_sum')
    ok = ok and control_ok
    return {'failures': audit.get('failures'), 'roles': rows,
            'control_end_observation': {'items_sum': control.get('items_sum'),
                                        'duplicates_across_pages': control.get('duplicates_across_pages'),
                                        'ok': control_ok},
            'ok': ok}


def row_category(row):
    kind = row.get('item_kind')
    if kind == 'file_reference':
        return 'file_portal' if row.get('interface') == 'portal_embedded_files' else 'file_index'
    return kind


def p3_key(row):
    kind = row.get('item_kind')
    if kind == 'file_reference':
        if row.get('interface') == 'portal_embedded_files':
            return dkey(kind, row.get('request_id'), row.get('source_pointer'),
                        row.get('dataset_uuid'), row.get('rel_path'))
        return dkey(kind, row.get('request_id'), row.get('source_pointer'), row.get('upstream_file_uuid'))
    return dkey(kind, row.get('request_id'), row.get('source_pointer'), row.get('upstream_id'))


def check_rows(product_dir, summary):
    p3 = Path(product_dir) / 'p3_expected_items.jsonl'
    p5 = Path(product_dir) / 'p5_settlement.jsonl'
    kinds = Counter()
    outcomes = Counter()
    malformed = []
    dup_keys = 0
    seen = set()
    with p3.open('r', encoding='utf-8') as a, p5.open('r', encoding='utf-8') as b:
        for n, (la, lb) in enumerate(zip(a, b), 1):
            ra, rb = json.loads(la), json.loads(lb)
            kind = row_category(ra)
            kinds[kind] += 1
            outcomes[rb.get('outcome')] += 1
            for field in ('request_id', 'source_pointer', 'source_sha256'):
                if not isinstance(ra.get(field), str) or not ra[field]:
                    malformed.append({'line': n, 'row': 'p3', 'field': field})
            if not HEX64.fullmatch(ra.get('source_sha256') or ''):
                malformed.append({'line': n, 'row': 'p3', 'field': 'source_sha256'})
            if kind == 'file_index' and not ra.get('upstream_file_uuid'):
                malformed.append({'line': n, 'row': 'p3', 'field': 'upstream_file_uuid'})
            if kind == 'file_portal' and (not ra.get('dataset_uuid') or not ra.get('rel_path')
                                          or ra.get('upstream_file_uuid') is not None):
                malformed.append({'line': n, 'row': 'p3', 'field': 'portal_identity'})
            if kind in ('dataset', 'source', 'sample') and not ra.get('upstream_id'):
                malformed.append({'line': n, 'row': 'p3', 'field': 'upstream_id'})
            k = p3_key(ra)
            if k in seen:
                dup_keys += 1
            else:
                seen.add(k)
            if p3_key(rb) != k:
                malformed.append({'line': n, 'row': 'p5', 'field': 'key_alignment'})
            expected_outcome = ('file_address_and_metadata_recorded' if kind in ('file_index', 'file_portal')
                                else 'metadata_stored_in_original_response')
            if rb.get('outcome') != expected_outcome:
                malformed.append({'line': n, 'row': 'p5', 'field': 'outcome_for_kind'})
        tail_a = sum(1 for _ in a)
        tail_b = sum(1 for _ in b)
    expected_kinds = {
        'dataset': summary.get('datasets'),
        'source': summary.get('explicit_sources'),
        'sample': summary.get('explicit_samples'),
        'file_index': summary.get('indexed_file_records'),
        'file_portal': summary.get('portal_embedded_file_observations'),
    }
    total = sum(kinds.values())
    expected_outcomes = summary.get('settlement_outcomes') or {}
    ok = (not malformed and dup_keys == 0 and tail_a == 0 and tail_b == 0
          and dict(kinds) == expected_kinds and dict(outcomes) == expected_outcomes
          and total == summary.get('expected_observations') == summary.get('settled_observations'))
    return {
        'rows': total,
        'kinds': dict(sorted(kinds.items())),
        'expected_kinds': dict(sorted(expected_kinds.items())),
        'outcomes': dict(sorted(outcomes.items())),
        'expected_outcomes': dict(sorted(expected_outcomes.items())),
        'duplicate_keys': dup_keys,
        'malformed': malformed[:20],
        'malformed_count': len(malformed),
        'trailing_rows': {'p3': tail_a, 'p5': tail_b},
        'ok': ok,
    }


def check_manifest_text(path, summary):
    n = 0
    dup = 0
    bad = 0
    seen = set()
    with Path(path).open('r', encoding='utf-8', errors='strict') as stream:
        for line in stream:
            n += 1
            if not CLT_LINE.match(line.rstrip('\n')):
                bad += 1
            k = dkey(line.rstrip('\n'))
            if k in seen:
                dup += 1
            else:
                seen.add(k)
    ok = n == summary.get('unique_clt_manifest_lines') and dup == 0 and bad == 0
    return {'lines': n, 'duplicate_lines': dup, 'bad_format': bad,
            'summary_unique_lines': summary.get('unique_clt_manifest_lines'), 'ok': ok}


def check_address_observations(path, summary):
    n = 0
    unique = set()
    errors = 0
    levels = Counter()
    with Path(path).open('r', encoding='utf-8') as stream:
        for line in stream:
            row = json.loads(line)
            n += 1
            unique.add(dkey(row.get('clt_manifest_line') or ''))
            if row.get('address_errors'):
                errors += 1
            levels[row.get('declared_access_level')] += 1
    indexed = (levels.get('public') or 0) + (levels.get('protected') or 0)
    ok = (n == summary.get('indexed_file_records') + (summary.get('portal_embedded_file_observations') or 0)
          and indexed == summary.get('indexed_file_records')
          and (levels.get(None) or 0) == summary.get('portal_embedded_file_observations')
          and len(unique) == summary.get('unique_clt_manifest_lines')
          and errors == 0)
    return {'rows': n, 'unique_clt_lines': len(unique), 'address_errors': errors,
            'declared_access_levels': {str(k): v for k, v in sorted(levels.items(), key=lambda kv: str(kv[0]))},
            'indexed_rows_with_level': indexed, 'ok': ok}


def check_interface_differences(path, summary):
    rows = load_json(path)
    causes = Counter(row.get('cause') for row in rows)
    size_disagree = sum(1 for row in rows if row.get('declared_size_disagreement'))
    same_path = sum(1 for row in rows if (row.get('indexed_same_path_records') or 0) > 0)
    arithmetic = (len(rows) + (summary.get('portal_paths_also_present_in_index') or 0)
                  == summary.get('portal_embedded_file_observations'))
    ok = (arithmetic and size_disagree == summary.get('portal_path_size_disagreements')
          and same_path == 0)
    return {'rows': len(rows), 'causes': dict(sorted(causes.items())),
            'declared_size_disagreement': size_disagree, 'same_path_matched': same_path,
            'arithmetic_ok': arithmetic, 'ok': ok}


def check_summary(summary, fixed=None):
    fields = dict(FIXED_COUNTS if fixed is None else fixed)
    bad = {k: summary.get(k) for k, v in fields.items() if summary.get(k) != v}
    portal = summary.get('portal_field_states') or {}
    portal_ok = sum(portal.values()) == summary.get('datasets') and set(portal) == {'empty_array', 'missing', 'nonempty_array'}
    cat_ok = sum((summary.get('root_dataset_categories') or {}).values()) == summary.get('datasets')
    access_ok = sum((summary.get('root_declared_access_levels') or {}).values()) == summary.get('datasets')
    sample_ok = sum((summary.get('sample_category_counts') or {}).values()) == summary.get('explicit_samples')
    source_ok = sum((summary.get('source_type_counts') or {}).values()) == summary.get('explicit_sources')
    obs_ok = (summary.get('expected_observations') == summary.get('settled_observations'))
    return {'fixed_values_mismatch': bad, 'portal_field_states_ok': portal_ok,
            'dataset_categories_ok': cat_ok, 'access_levels_ok': access_ok,
            'sample_categories_ok': sample_ok, 'source_types_ok': source_ok,
            'observations_settled_ok': obs_ok,
            'ok': not bad and portal_ok and cat_ok and access_ok and sample_ok and source_ok and obs_ok}


def run_checks(product_dir, manifest, ingest, fixed=None):
    summary = load_json(Path(product_dir) / 'summary.json')
    audit = load_json(Path(product_dir) / 'pagination_audit.json')
    results = {
        'schema': 'ptkb/l1-inventory-verification/1',
        'object': 'PTS-000023',
        'product': 'pts/PTS-000023/L1/inventory/20261125',
        'manifest_sha256': None,
        'checks': {
            'members': check_members(product_dir, manifest, ingest),
            'pagination': check_pagination(audit, summary),
            'rows': check_rows(product_dir, summary),
            'download_manifest': check_manifest_text(Path(product_dir) / 'download_manifest.txt', summary),
            'address_observations': check_address_observations(Path(product_dir) / 'file_address_observations.jsonl', summary),
            'interface_differences': check_interface_differences(Path(product_dir) / 'file_interface_differences.json', summary),
            'summary': check_summary(summary, fixed),
        },
        'scope': {
            'covered': ['manifest member identity', 'pagination exact totals',
                        'p3/p5 row completeness and alignment', 'CLT manifest line identity',
                        'address observation completeness', 'interface difference arithmetic',
                        'summary counter decomposition'],
            'not_covered': ['address or size truthfulness', 'any transfer execution',
                            'license or access authorization', 'semantic adjudication'],
        },
        'formal_acceptance': False,
    }
    keys = list(results['checks'])
    results['checks_passed'] = sum(1 for k in keys if results['checks'][k]['ok'])
    results['checks_total'] = len(keys)
    results['ok'] = all(results['checks'][k]['ok'] for k in keys)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dir', type=Path, required=True)
    parser.add_argument('--manifest-sha', required=True)
    parser.add_argument('--kb-base', required=True)
    parser.add_argument('--manifest-file', type=Path,
                        help='local copy of the registered manifest (selftest); still checked against sha')
    parser.add_argument('--token-env', default='/home/lyyyu/projects/cpath_wiki_skill/.env')
    parser.add_argument('--ingest-hashes', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()

    if args.manifest_file:
        raw = args.manifest_file.read_bytes()
        manifest, manifest_sha = parse_manifest(raw, args.manifest_sha), args.manifest_sha
    else:
        token = None
        for line in Path(args.token_env).read_text().splitlines():
            if line.startswith('HF_TOKEN='):
                token = line.split('=', 1)[1].strip().strip('"').strip("'")
        if not token:
            raise SystemExit('HF_TOKEN not found')
        manifest, manifest_sha = fetch_registered_manifest(args.kb_base, token, args.manifest_sha)
    ingest = {row['path']: row for row in load_json(args.ingest_hashes)}
    results = run_checks(args.dir, manifest, ingest)
    results['manifest_sha256'] = manifest_sha
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(results, ensure_ascii=False, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'ok': results['ok'], 'checks': f"{results['checks_passed']}/{results['checks_total']}"}))
    return 0 if results['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())