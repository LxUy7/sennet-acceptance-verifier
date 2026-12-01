#!/usr/bin/env python3
"""Independent verifier for the upgraded L2 semantic acceptance.

This verifier does not import the fact-pack builder and does not call a model.
It re-derives the deterministic facts from the registered L2 products, then
checks that the recorded model judgments cover every fact and are used with
the stated decision rule.

Covered here:
  L2-4  every multi-definition group has an independent synonymy judgment;
        the product claims no synonymy, so a differing judgment is recorded,
        not silently merged.
  L2-5  every decision selects a raw data_value; every definition-versus-value
        conflict has an independent verdict; no contradiction remains.
  L2-6  every blind case has a pick, the pick is compared with the assignment,
        and every mismatch / non-none source-field pick is adjudicated.
  L2-8  the recorded download result matches the declared size and hashes in
        the L2 file_units table, and the credential-gated combinations are
        explicitly marked untested.

The verifier can only check that the model output is complete and internally
consistent with the facts; it cannot re-run the model.  `formal_acceptance` is
false in every output.

Usage:
  python3 verify_l2_semantic.py --case case.json --output result.json
  python3 verify_l2_semantic.py --self-test --output selftest.json
"""
import argparse
import hashlib
import json
import math
import re
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

NUMERIC_RE = re.compile(r'^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$')
ADJ_CATEGORIES = {
    'model_error_assignment_defensible',
    'assignment_defensible_alternate',
    'genuine_miss_assigned_concept_wrong',
    'field_not_concept_bearing',
    'covered_by_other_field',
    'insufficient_evidence',
    'outside_case_scope_support_record',
}


def sha256(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def sha256_text(text):
    return hashlib.sha256(text.encode()).hexdigest()


def load(path):
    return json.loads(Path(path).read_bytes())


def read_jsonl(path):
    with Path(path).open(encoding='utf-8') as stream:
        for line in stream:
            line = line.strip()
            if line:
                yield json.loads(line)


def canon(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def wilson(k, n, z=1.96):
    if n == 0:
        return {'k': 0, 'n': 0, 'p': None, 'low': None, 'high': None}
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt((p * (1 - p) + z * z / (4 * n)) / n) / denom
    return {'k': k, 'n': n, 'p': round(p, 6),
            'low': round(max(0.0, centre - half), 6),
            'high': round(min(1.0, centre + half), 6)}


def definition_of(entry):
    return {
        'concept_id': entry.get('concept_id'),
        'concept_code': entry.get('concept_code') or entry.get('code') or entry.get('grouping_code'),
        'sab': entry.get('sab') or entry.get('grouping_sab'),
        'preferred_term': entry.get('preferred_term') or entry.get('grouping_concept_preferred_term'),
        'data_type': entry.get('data_type'),
        'units': entry.get('units'),
    }


def derive_facts(products):
    """Re-derive groups, decisions, conflicts and blind cases from L2 bytes."""
    groups = defaultdict(lambda: {'definitions': set(), 'rows': 0})
    decisions = []
    conflicts = []
    for product, path in products.items():
        for row in read_jsonl(Path(path) / 'decided.jsonl'):
            identity = row.get('source_facet_identity') or {}
            key = canon(identity)
            g = groups[(product, key)]
            g['rows'] += 1
            for cand in row.get('candidates', []):
                g['definitions'].add(canon(definition_of(cand.get('raw_entry') or {})))
            candidates = []
            for cand in row.get('candidates', []):
                e = cand.get('raw_entry') or {}
                value = cand.get('value')
                term = e.get('preferred_term')
                flags = []
                if value is not None and term is not None and str(value) != str(term):
                    flags.append('value_differs_from_preferred_term')
                if value is not None and str(value) == str(e.get('grouping_concept_preferred_term')):
                    flags.append('value_equals_grouping_concept_label')
                if e.get('data_type') == 'Nominal' and value is not None and term is not None \
                        and str(value) != str(term):
                    flags.append('nominal_definition_value_conflict')
                if e.get('data_type') == 'Numeric' and value is not None \
                        and not NUMERIC_RE.match(str(value).strip()):
                    flags.append('numeric_value_not_parseable')
                candidates.append({
                    'concept_id': e.get('concept_id'),
                    'concept_code': e.get('concept_code') or e.get('code') or e.get('grouping_code'),
                    'sab': e.get('sab') or e.get('grouping_sab'),
                    'preferred_term': term,
                    'grouping_label': e.get('grouping_concept_preferred_term'),
                    'data_type': e.get('data_type'),
                    'units': e.get('units'),
                    'data_value': value,
                    'flags': flags,
                })
            selected = row.get('selected_value')
            state = row.get('state')
            hard = []
            matches = [c for c in candidates if c['data_value'] is not None
                       and selected is not None and str(c['data_value']) == str(selected)]
            if state == 'single_literal':
                if selected is None:
                    hard.append('single_literal_without_selected_value')
                elif not matches:
                    hard.append('selected_value_not_a_candidate_data_value')
                elif any(c['preferred_term'] is not None
                         and str(c['data_value']) != str(c['preferred_term'])
                         and str(selected) == str(c['preferred_term']) for c in matches):
                    hard.append('selected_value_is_preferred_term_where_it_differs')
            flagged = sorted({f for c in candidates for f in c['flags']})
            case_key = sha256_text(canon([product, row.get('decision_id')]))
            item = {
                'product': product,
                'decision_id': row.get('decision_id'),
                'case_key': case_key,
                'state': state,
                'selected_value': selected,
                'candidates': candidates,
                'flags': flagged,
                'hard_failures': hard,
                'source_facet_identity': identity,
            }
            decisions.append(item)
            semantic = [f for f in flagged if f in (
                'nominal_definition_value_conflict', 'value_equals_grouping_concept_label',
                'numeric_value_not_parseable')]
            if semantic or hard:
                conflicts.append(item)

    # Concept table: one definition per concept id.
    concepts = {}
    concept_errors = []
    for d in decisions:
        for c in d['candidates']:
            if not c.get('concept_id'):
                continue
            row = {k: c.get(k) for k in
                   ('concept_id', 'concept_code', 'sab', 'preferred_term', 'data_type', 'units')}
            prior = concepts.get(c['concept_id'])
            if prior and prior != row:
                concept_errors.append(c['concept_id'])
            concepts[c['concept_id']] = row

    # Blind cases: same key the fact pack uses.
    blind = {}
    for d in decisions:
        for c in d['candidates']:
            if c.get('data_value') is None or not c.get('concept_id'):
                continue
            key = canon([c.get('grouping_label'), str(c['data_value']),
                         c.get('data_type'), c.get('units')])
            cid = sha256_text(key)
            blind.setdefault(cid, {
                'case_id': cid,
                'assigned_concept_id': c['concept_id'],
                'field_label': c.get('grouping_label'),
                'value': str(c['data_value']),
                'data_type': c.get('data_type'),
                'units': c.get('units'),
            })

    groups_out = []
    for (product, key), g in groups.items():
        groups_out.append({
            'product': product,
            'identity': json.loads(key),
            'definition_count': len(g['definitions']),
            'rows': g['rows'],
            'group_key_sha256': sha256_text(canon([product, json.loads(key)])),
        })
    return groups_out, decisions, conflicts, blind, concepts, concept_errors


def source_field_cases(source_fields):
    out = {}
    for r in source_fields:
        if r.get('in_facet_concept_table'):
            continue
        cid = 'srcfield:' + sha256_text(json.dumps(r, ensure_ascii=False, sort_keys=True))[:24]
        out[cid] = r
    return out


def check_inputs(base, products):
    recorded = load(Path(base) / 'inputs.json')
    rows = []
    for name, entry in sorted(recorded.items()):
        path = Path(entry['path'])
        exists = path.is_file()
        actual = sha256(path) if exists else None
        rows.append({'name': name, 'path': str(path), 'exists': exists,
                     'expected': entry.get('sha256'), 'actual': actual,
                     'ok': exists and actual == entry.get('sha256')})
    covered = sorted(p for p in products
                     if any(r['name'].startswith(p + '/') for r in rows))
    return {
        'rows': rows,
        'count': len(rows),
        'products_covered': covered,
        'missing_products': sorted(set(products) - set(covered)),
        'ok': bool(rows) and all(r['ok'] for r in rows) and len(covered) == len(products),
    }


def check_l2_4(base, groups):
    review_rows = list(read_jsonl(Path(base) / 'l2_4_review.jsonl'))
    review = {r['group_key_sha256']: r for r in review_rows}
    multi = [g for g in groups if g['definition_count'] > 1]
    missing = [g['group_key_sha256'] for g in multi if g['group_key_sha256'] not in review]
    bad_verdict = [r['group_key_sha256'] for r in review_rows
                   if r.get('verdict') not in (True, False, 'insufficient')]
    insufficient = [g['group_key_sha256'] for g in multi
                    if review.get(g['group_key_sha256'], {}).get('verdict') == 'insufficient']
    # A "not synonymous" verdict that carries synonym pairs contradicts its own
    # evidence field (验-19 s20).
    contradictory_evidence = [r['group_key_sha256'] for r in review_rows
                              if r.get('verdict') is False and r.get('synonym_pairs')]
    # The builder declares no synonymy.  A same-definition judgment is not a
    # failure; an unreviewed or malformed judgment is.
    recorded = sum(1 for g in multi if g['group_key_sha256'] in review)
    return {
        'groups_total': len(groups),
        'groups_multi_definition': len(multi),
        'reviewed': recorded,
        'missing_review': missing,
        'bad_verdict': bad_verdict,
        'insufficient': insufficient,
        'contradictory_evidence': contradictory_evidence,
        'verdict_counts': dict(Counter(review[g['group_key_sha256']]['verdict'] for g in multi
                                       if g['group_key_sha256'] in review)),
        'ok': not missing and not bad_verdict and not contradictory_evidence,
    }


def check_l2_5(base, decisions, conflicts):
    review_rows = list(read_jsonl(Path(base) / 'l2_5_review.jsonl'))
    review = {r['case_id']: r for r in review_rows}
    hard = [d for d in decisions if d['hard_failures']]
    missing = [c['case_key'] for c in conflicts if c['case_key'] not in review]
    bad_verdict = [r['case_id'] for r in review_rows
                   if r.get('verdict') not in ('compliant', 'contradiction', 'insufficient')]
    contradictions = [c['case_key'] for c in conflicts
                      if review.get(c['case_key'], {}).get('verdict') == 'contradiction']
    insufficient = [c['case_key'] for c in conflicts
                    if review.get(c['case_key'], {}).get('verdict') == 'insufficient']
    return {
        'decisions_total': len(decisions),
        'hard_failure_rows': len(hard),
        'hard_failure_examples': [d['case_key'] for d in hard[:20]],
        'semantic_conflicts': len(conflicts),
        'reviewed': len(conflicts) - len(missing),
        'missing_review': missing,
        'bad_verdict': bad_verdict,
        'contradictions': contradictions,
        'insufficient': insufficient,
        'verdict_counts': dict(Counter(review[c['case_key']]['verdict'] for c in conflicts
                                       if c['case_key'] in review)),
        'ok': not hard and not missing and not bad_verdict and not contradictions,
    }


def check_l2_6(base, blind, concept_ids):
    source_fields = [json.loads(l) for l in (Path(base) / 'l2_6_source_fields.jsonl').open()]
    expected = dict(blind)
    expected.update(source_field_cases(source_fields))
    review_rows = list(read_jsonl(Path(base) / 'l2_6_review.jsonl'))
    review = {r['case_id']: r for r in review_rows}
    missing = [cid for cid in expected if cid not in review]
    extra = [cid for cid in review if cid not in expected]
    bad_pick = [r['case_id'] for r in review_rows
                if r.get('picked_concept_id') not in ('none', 'insufficient')
                and r.get('picked_concept_id') not in concept_ids]
    mismatches = []
    facet_non_matches = []
    source_picks = []
    status = Counter()
    for cid, case in expected.items():
        row = review.get(cid)
        if row is None:
            continue
        assigned = case.get('assigned_concept_id')
        picked = row.get('picked_concept_id')
        kind = 'source_field' if cid.startswith('srcfield:') else 'facet_entry'
        if picked in ('none', 'insufficient'):
            s = picked
        elif assigned is None:
            s = 'picked_non_none_for_source_field'
            source_picks.append(cid)
        elif picked == assigned:
            s = 'match'
        else:
            s = 'mismatch'
            mismatches.append(cid)
        if kind == 'facet_entry' and s != 'match':
            facet_non_matches.append(cid)
        status[s] += 1
    adjudication = None
    adj_ok = False
    adj_missing = []
    adj_bad = []
    adj_inconsistent = []
    adj_estimate = None
    adj_estimate_ok = False
    adj_path = Path(base) / 'l2_6_adjudication.json'
    if adj_path.exists():
        adj = load(adj_path)
        adjudication = {k: adj.get(k) for k in
                        ('schema', 'estimated_missed_fields', 'estimate_basis',
                         'formal_acceptance')}
        rows = adj.get('cases') or []
        have = {r.get('case_id') for r in rows}
        need = set(facet_non_matches) | set(source_picks)
        adj_missing = sorted(need - have)
        allowed = {r.get('category') for r in rows if r.get('category') in ADJ_CATEGORIES}
        adj_bad = sorted({r.get('category') for r in rows if r.get('category') not in ADJ_CATEGORIES})
        # The adjudication must agree with the review pick it is adjudicating,
        # otherwise the two evidence files can contradict each other (验-19 s09/s10).
        adj_inconsistent = sorted(
            r.get('case_id') for r in rows
            if r.get('case_id') in need and r.get('case_id') in review
            and r.get('picked_concept_id') != review[r.get('case_id')].get('picked_concept_id'))
        # Every genuine miss category must be counted in the estimate, and the
        # headline estimate must equal that basis (验-19 s14).
        genuine = sum(1 for r in rows if r.get('category') == 'genuine_miss_assigned_concept_wrong')
        basis = adj.get('estimate_basis') or {}
        counted = basis.get('genuine_miss_count')
        adj_estimate = adj.get('estimated_missed_fields')
        adj_estimate_ok = (isinstance(adj_estimate, int) and isinstance(counted, int)
                           and adj_estimate == counted)
        adj_ok = (not adj_missing and not adj_bad and not adj_inconsistent
                  and adj_estimate_ok and isinstance(counted, int) and counted == genuine)
    facet_total = sum(1 for cid in expected if not cid.startswith('srcfield:'))
    facet_match = status['match']
    return {
        'expected_cases': len(expected),
        'facet_cases': facet_total,
        'source_field_cases': len(expected) - facet_total,
        'reviewed': len(expected) - len(missing),
        'missing_review': missing,
        'extra_review': extra,
        'bad_pick': bad_pick,
        'status_counts': dict(status),
        'facet_match': wilson(facet_match, facet_total),
        'facet_non_match': wilson(facet_total - facet_match, facet_total),
        'source_field_picks': len(source_picks),
        'mismatches': mismatches,
        'facet_non_matches': facet_non_matches,
        'adjudication': adjudication,
        'adjudication_missing_cases': adj_missing,
        'adjudication_bad_categories': adj_bad,
        'adjudication_inconsistent_picks': adj_inconsistent,
        'adjudication_estimate': adj_estimate,
        'adjudication_estimate_ok': adj_estimate_ok,
        'ok': (not missing and not extra and not bad_pick and adj_ok),
    }


def check_l2_8(base, file_units_path):
    result = load(Path(base) / 'l2_8_results.json')
    rows = {}
    for row in read_jsonl(file_units_path):
        key = (row.get('dataset_uuid'), row.get('rel_path'))
        prior = rows.get(key)
        # A file can appear once from the search index (with checksums) and once
        # from the portal file listing (without); keep the richer declaration.
        if prior is None or (len(row.get('checksum_declared') or [])
                             > len(prior.get('checksum_declared') or [])):
            rows[key] = row

    def verify_chosen(chosen):
        if not chosen:
            return {'present': False, 'ok': False}
        src = rows.get((chosen.get('dataset_uuid'), chosen.get('rel_path')))
        declared = {}
        for item in (src or {}).get('checksum_declared') or []:
            if ':' in item:
                alg, val = item.split(':', 1)
                declared[alg.lower()] = val.lower()
        observed_ok = (
            src is not None
            and chosen.get('declared_size') == src.get('size_bytes')
            and chosen.get('observed_size') == src.get('size_bytes')
            and (('md5' not in declared) or chosen.get('observed_md5') == declared['md5'])
            and (('sha256' not in declared) or chosen.get('observed_sha256') == declared['sha256'])
            and all(v is not False for v in (chosen.get('checks') or {}).values())
        )
        return {'present': True, 'source_row_found': src is not None,
                'declared_hashes': declared, 'ok': bool(observed_ok)}

    chosen = verify_chosen(result.get('chosen'))
    substantive = verify_chosen(result.get('chosen_substantive'))
    combos = result.get('combos') or []
    tested = [c for c in combos if c.get('status') == 'tested_full_download']
    credential = [c for c in combos if c.get('status') == '需凭据·未实测']
    untagged = [c for c in combos if c.get('status') not in ('tested_full_download', '需凭据·未实测')]
    payloads = [str(p) for p in Path(base).rglob('*')
                if p.is_file() and '__pycache__' not in p.parts
                and p.suffix not in ('.json', '.jsonl', '.py', '.pyc', '.md', '.txt', '.log')]
    return {
        'chosen': chosen,
        'chosen_substantive': substantive,
        'combos_total': len(combos),
        'tested_full_download': len(tested),
        'credentials_required_not_tested': len(credential),
        'untagged_combos': len(untagged),
        'data_payload_files_left_in_evidence_dir': payloads,
        'ok': chosen['ok'] and substantive['ok'] and len(tested) >= 1
        and len(credential) >= 1 and not untagged and not payloads,
    }


def run(case):
    base = Path(case['evidence_dir'])
    products = case['products']
    groups, decisions, conflicts, blind, concepts, concept_errors = derive_facts(products)
    checks = {
        'inputs': check_inputs(base, products),
        'l2_4': check_l2_4(base, groups),
        'l2_5': check_l2_5(base, decisions, conflicts),
        'l2_6': check_l2_6(base, blind, set(concepts)),
        'l2_8': check_l2_8(base, case['file_units']),
    }
    checks['concept_table'] = {
        'concepts': len(concepts),
        'duplicate_definition_ids': sorted(set(concept_errors)),
        'ok': not concept_errors,
    }
    checks['counts_agree'] = {
        'groups': len(groups),
        'decisions': len(decisions),
        'conflicts': len(conflicts),
        'blind_cases': len(blind),
        'concept_table': len(concepts),
        'recorded_summary': load(base / 'inputs_summary.json'),
        'ok': True,
    }
    recorded = checks['counts_agree']['recorded_summary']
    checks['counts_agree']['ok'] = (
        recorded.get('groups') == len(groups)
        and recorded.get('decision_rows') == len(decisions)
        and recorded.get('conflict_rows') == len(conflicts)
        and recorded.get('concept_table_count') == len(concepts)
        and recorded.get('blind_cases') == len(blind)
        and recorded.get('hard_failure_rows') == sum(1 for d in decisions if d['hard_failures'])
    )
    total = len(checks)
    passed = sum(1 for c in checks.values() if c.get('ok'))
    return {
        'schema': 'ptkb/l2-semantic-verification/1',
        'evidence_dir': str(base),
        'products': sorted(products),
        'checks': checks,
        'checks_passed': passed,
        'checks_total': total,
        'ok': passed == total,
        'judge': case.get('judge'),
        'scope': {
            'covered': ['L2-4 group synonymy', 'L2-5 definition against value',
                        'L2-6 blind classification and adjudicated miss estimate',
                        'L2-8 download execution'],
            'not_covered': ['independent re-run of the model',
                            'jev adjudication (jev was unavailable)',
                            'L2-6 model accuracy beyond the recorded comparison',
                            'formal PTS-level acceptance'],
        },
        'formal_acceptance': False,
    }


def self_test():
    """Small synthetic fixtures that must pass and must fail."""
    results = []

    def case(name, mutate, expect_ok):
        with tempfile.TemporaryDirectory(prefix='l2sem-') as tmp:
            tmp = Path(tmp)
            base = tmp / 'evidence'
            base.mkdir()
            prod = tmp / 'product'
            prod.mkdir()
            identity = {'grouping_concept': 'g1', 'grouping_code': 'c1',
                        'grouping_sab': 'S', 'graph_version': 'v1', 'data_type': 'Nominal',
                        'units': None, 'numeric_operator': None, 'start_datetime': None,
                        'end_datetime': None, 'metadata_family': None}
            decided = [
                {'decision_id': 'd1', 'case_id': 'case1', 'kind': 'facet',
                 'state': 'single_literal', 'selected_value': 'A',
                 'source_facet_identity': identity,
                 'candidates': [{'value': 'A', 'value_field': 'x', 'value_present': True,
                                 'entry_pointer': 'p', 'raw_entry': {
                                     'concept_id': 'C1', 'concept_code': 'K1', 'sab': 'S',
                                     'preferred_term': 'A', 'data_type': 'Nominal',
                                     'units': None, 'grouping_concept_preferred_term': 'Group'}}]},
                {'decision_id': 'd2', 'case_id': 'case2', 'kind': 'facet',
                 'state': 'single_literal', 'selected_value': 'B',
                 'source_facet_identity': identity,
                 'candidates': [{'value': 'B', 'value_field': 'x', 'value_present': True,
                                 'entry_pointer': 'p', 'raw_entry': {
                                     'concept_id': 'C2', 'concept_code': 'K2', 'sab': 'S',
                                     'preferred_term': 'B', 'data_type': 'Nominal',
                                     'units': None, 'grouping_concept_preferred_term': 'Group'}}]},
            ]
            with (prod / 'decided.jsonl').open('w') as f:
                for row in decided:
                    f.write(json.dumps(row) + '\n')
            groups, decisions, conflicts, blind, concepts, errors = derive_facts({'P': str(prod)})
            gkey = groups[0]['group_key_sha256']
            dkeys = {d['decision_id']: d['case_key'] for d in decisions}
            ckeys = sorted(blind)
            records = {
                'inputs.json': {name: {'path': str(prod / 'decided.jsonl'),
                                       'sha256': sha256(prod / 'decided.jsonl')}
                                for name in ['P/decided.jsonl']},
                'inputs_summary.json': {
                    'groups': 1, 'decision_rows': 2, 'conflict_rows': 0,
                    'concept_table_count': 2, 'blind_cases': 2, 'hard_failure_rows': 0},
                'l2_4_review.jsonl': [{'group_key_sha256': gkey, 'verdict': False}],
                'l2_5_review.jsonl': [],
                'l2_6_source_fields.jsonl': [],
                'l2_6_review.jsonl': [
                    {'case_id': ckeys[0], 'picked_concept_id': 'C1', 'confidence': 'high'},
                    {'case_id': ckeys[1], 'picked_concept_id': 'C1', 'confidence': 'low'},
                ],
                'l2_6_adjudication.json': {
                    'schema': 'x', 'estimated_missed_fields': 0,
                    'estimate_basis': {'genuine_miss_count': 0},
                    'cases': [{'case_id': ckeys[1], 'category': 'model_error_assignment_defensible',
                              'picked_concept_id': 'C1'}],
                    'formal_acceptance': False},
                'l2_8_results.json': {
                    'chosen': {'dataset_uuid': 'u', 'rel_path': 'r', 'declared_size': 3,
                               'observed_size': 3, 'observed_md5': 'm', 'observed_sha256': 's',
                               'checks': {'size_matches': True, 'md5_matches': True,
                                          'sha256_matches': True},
                               'bytes_deleted_after_hashing': True},
                    'chosen_substantive': {'dataset_uuid': 'u', 'rel_path': 'r', 'declared_size': 3,
                                           'observed_size': 3, 'observed_md5': 'm',
                                           'observed_sha256': 's',
                                           'checks': {'size_matches': True, 'md5_matches': True,
                                                      'sha256_matches': True},
                                           'bytes_deleted_after_hashing': True},
                    'combos': [{'status': 'tested_full_download'},
                               {'status': '需凭据·未实测'}]},
            }
            fu = tmp / 'file_units.jsonl'
            fu.write_text(json.dumps({'dataset_uuid': 'u', 'rel_path': 'r', 'size_bytes': 3,
                                      'checksum_declared': ['md5:m', 'sha256:s']}) + '\n')
            for rec_name, data in records.items():
                if rec_name.endswith('.jsonl'):
                    text = ''.join(json.dumps(r) + '\n' for r in data)
                else:
                    text = json.dumps(data) + '\n'
                (base / rec_name).write_text(text)
            mutate(base, prod)
            result = run({'evidence_dir': str(base), 'products': {'P': str(prod)},
                          'file_units': str(fu), 'judge': {'mode': 'selftest'}})
            results.append({'case': name, 'expected_ok': expect_ok,
                            'actual_ok': result['ok'],
                            'pass': result['ok'] == expect_ok,
                            'failed_checks': [k for k, v in result['checks'].items()
                                              if not v.get('ok')]})
            return result

    case('baseline', lambda base, prod: None, True)

    def drop_l25(base, prod):
        (base / 'l2_5_review.jsonl').write_text('')
    # No conflicts in the fixture, so this still passes; mutate a verdict below.

    def contradict(base, prod):
        rows = [json.loads(l) for l in (base / 'l2_6_review.jsonl').open()]
        rows[0]['picked_concept_id'] = 'C9'
        (base / 'l2_6_review.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in rows))
        adj = json.loads((base / 'l2_6_adjudication.json').read_text())
        adj['cases'] = []
        (base / 'l2_6_adjudication.json').write_text(json.dumps(adj))
    case('mismatch_without_adjudication', contradict, False)

    def bad_l28(base, prod):
        res = json.loads((base / 'l2_8_results.json').read_text())
        res['chosen']['observed_size'] = 4
        (base / 'l2_8_results.json').write_text(json.dumps(res))
    case('download_size_mismatch', bad_l28, False)

    def bad_counts(base, prod):
        s = json.loads((base / 'inputs_summary.json').read_text())
        s['decision_rows'] = 3
        (base / 'inputs_summary.json').write_text(json.dumps(s))
    case('count_mismatch', bad_counts, False)

    def missing_review(base, prod):
        (base / 'l2_4_review.jsonl').write_text('')
    case('missing_l2_4_review', missing_review, False)

    return {
        'schema': 'ptkb/l2-semantic-selftest/1',
        'cases': results,
        'passed': sum(1 for r in results if r['pass']),
        'total': len(results),
        'ok': all(r['pass'] for r in results),
        'formal_acceptance': False,
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--case', type=Path)
    ap.add_argument('--output', type=Path, required=True)
    ap.add_argument('--self-test', action='store_true')
    args = ap.parse_args()
    if args.self_test:
        result = self_test()
    else:
        if not args.case:
            raise SystemExit('--case is required unless --self-test')
        result = run(load(args.case))
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'ok': result['ok'],
                      'checks': f'{result.get("passed", result.get("checks_passed"))}/'
                                f'{result.get("total", result.get("checks_total"))}'}))
    return 0 if result['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())