#!/usr/bin/env python3
"""Independently re-read native L1 to verify L2/L3 development proposals.

Does not import the builder. A successful result is mechanical verification,
not semantic adjudication, held-out qualification or formal acceptance.
"""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
from jsonschema import Draft202012Validator


def read(path):
    return json.loads(path.read_bytes())


def lines(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def encoded(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True, allow_nan=False)


def equal(left, right):
    return encoded(left) == encoded(right)


def resolve(value, ptr):
    if ptr == '':
        return value
    for part in ptr.removeprefix('/').split('/'):
        part = part.replace('~1', '/').replace('~0', '~')
        value = value[int(part)] if isinstance(value, list) else value[part]
    return value


def leaf_paths(value, path=''):
    if isinstance(value, dict) and value:
        for key, child in value.items():
            escaped = key.replace('~', '~0').replace('/', '~1')
            yield from leaf_paths(child, path + '/' + escaped)
    elif isinstance(value, list) and value:
        for child in value:
            yield from leaf_paths(child, path + '/*')
    else:
        yield path, value


def donors(raw):
    if raw.get('entity_type') == 'Donor':
        return {raw['uuid']}
    found = {d['uuid'] for d in raw.get('donors', [])}
    if isinstance(raw.get('donor'), dict) and raw['donor'].get('uuid'):
        found.add(raw['donor']['uuid'])
    return found


def expected_value_field(entry, rules):
    """Independent derivation: the rules name one value field per known data_type."""
    data_type = entry.get('data_type')
    fields = rules['value_selection']['fields']
    if data_type not in fields:
        return None, False
    return fields[data_type]['value_field'], True


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--run', type=Path, required=True)
    p.add_argument('--proposal', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    a = p.parse_args()
    schema = read(a.proposal / 'layer2/schema.json')
    Draft202012Validator.check_schema(schema)
    schema_rows = 0
    for filename, name in [('layer2/records.jsonl', 'record'), ('layer2/label.jsonl', 'case'),
                           ('layer2/decided.jsonl', 'decision'), ('layer2/file_units.jsonl', 'file_unit'),
                           ('layer3/unit_annotations.jsonl', 'unit_annotation'),
                           ('layer2/stain_disposition.jsonl', 'stain_disposition'),
                           ('layer2/image_file_roles.jsonl', 'image_file_role'),
                           ('layer2/dataset_image_selection.jsonl', 'dataset_image_selection'),
                           ('layer2/component_relations.jsonl', 'component_relation'),
                           ('layer2/granularity.jsonl', 'granularity'),
                           ('layer2/parent_metadata_inheritance.jsonl', 'parent_metadata_inheritance'),
                           ('layer2/processing_source_image_references.jsonl',
                            'processing_source_image_reference')]:
        if not (a.proposal / filename).exists():
            continue
        validator = Draft202012Validator({**schema, '$ref': '#/$defs/' + name})
        for row in lines(a.proposal / filename):
            validator.validate(row)
            schema_rows += 1
    expected = {}
    originals = {}
    for folder in (a.run / 'requests').iterdir():
        if not (folder / 'result.json').exists():
            continue
        meta = read(folder / 'result.json')
        raw = (folder / 'body.decoded.bin').read_bytes()
        sha = hashlib.sha256(raw).hexdigest()
        assert sha == meta['decoded_sha256'] and meta['http_status'] == 200
        originals[sha] = json.loads(raw)
        if folder.name.startswith('end-observation-'):
            continue
        table = ('datasets' if folder.name.startswith('datasets-page-') else
                 'portal_files' if folder.name.startswith('portal-files-') else
                 'files' if folder.name.startswith('files-') else 'related_entities')
        for ordinal, hit in enumerate(originals[sha]['hits']['hits']):
            row = hit['_source']
            uid = row['file_uuid'] if table == 'files' else row['uuid']
            rid = f'hubmap:{table}:{uid}'
            assert rid not in expected, 'Repeated upstream record ID'
            expected[rid] = {'raw': row, 'table': table, 'source': {'source_sha256': sha,
                'source_pointer': f'/hits/hits/{ordinal}/_source', 'request_id': meta['id']}}
    records = {r['rid']: r for r in lines(a.proposal / 'layer2/records.jsonl')}
    assert len(records) == len(expected), 'Record count mismatch'
    assert records.keys() == expected.keys(), 'Silent omission or extra record'
    field_counts, field_types, field_nonblank = Counter(), defaultdict(Counter), Counter()
    for rid, record in records.items():
        wanted = expected[rid]
        assert equal(record['raw'], wanted['raw']), 'Raw record value changed'
        assert equal(record['source'], wanted['source']), 'Raw record locator changed'
        assert record['upstream_acceptance'] == 'not_verified_accepted'
        table = wanted['table']
        typ = 'File' if table == 'files' else wanted['raw'].get('entity_type', 'Unknown')
        for path, value in leaf_paths(wanted['raw']):
            key = (table, typ, path)
            field_counts[key] += 1
            field_types[key][type(value).__name__] += 1
            field_nonblank[key] += value is not None and value != '' and value != [] and value != {}
    field_rows = lines(a.proposal / 'layer2/field_disposition.jsonl')
    assert len(field_rows) == len(field_counts), 'Field coverage denominator mismatch'
    assert {(r['table'], r['entity_type'], r['field_path']) for r in field_rows} == set(field_counts)
    for row in field_rows:
        key = (row['table'], row['entity_type'], row['field_path'])
        assert row['observations'] == field_counts[key]
        assert equal(row['types'], field_types[key])
        assert row['nonblank_observations'] == field_nonblank[key]
        assert row['disposition'] in ('all_blank_observed', 'identifier_key', 'record_metadata', 'unclear')
        if row['disposition'] == 'all_blank_observed':
            assert not field_nonblank[key]
        if row['disposition'] in ('identifier_key', 'record_metadata'):
            assert row['definition_basis'], 'Undefined field silently classified'
    roots = {v['raw']['uuid']: v for v in expected.values() if v['table'] == 'datasets'}
    canonical_donors = {v['raw']['uuid']: (rid, v) for rid, v in expected.items()
                        if v['table'] == 'related_entities' and v['raw'].get('entity_type') == 'Donor'}
    root_donors = {uid: donors(v['raw']) for uid, v in roots.items()}
    observed_donors = set().union(*root_donors.values())
    rules = read(a.proposal / 'rules/build_rules.json')
    ext = set(rules['image_extension_candidates'])
    file_observations = []
    for rid, record in expected.items():
        if record['table'] == 'files':
            file_observations.append((record['raw']['dataset_uuid'], record['raw'], record['source']))
        elif record['table'] == 'portal_files':
            for i, row in enumerate(record['raw'].get('files', [])):
                file_observations.append((record['raw']['uuid'], row,
                    {**record['source'], 'source_pointer': record['source']['source_pointer'] + '/files/' + str(i)}))
    eligible = set()
    expected_image_evidence = defaultdict(list)
    for uid, raw, source in file_observations:
        if Path(raw['rel_path']).suffix.lower() in ext:
            eligible.update(root_donors[uid])
            for donor in root_donors[uid]:
                expected_image_evidence[donor].append((uid, raw['rel_path'], source['source_sha256'], source['source_pointer']))
    cases_list = lines(a.proposal / 'layer2/label.jsonl')
    cases = {row['case_id']: row for row in cases_list}
    assert len(cases_list) == len(cases) and set(cases) == eligible
    for uid, case in cases.items():
        assert case['identity_kind'] == 'upstream_Donor_not_asserted_patient'
        assert set(case['dataset_ids']) == {k for k, ids in root_donors.items() if uid in ids}
        observed = [(e['dataset_uuid'], e['rel_path'], e['source_sha256'], e['source_pointer']) for e in case['image_evidence']]
        assert sorted(observed) == sorted(expected_image_evidence[uid])
        assert not case['formal_acceptance']
    excluded = lines(a.proposal / 'layer2/eligibility_unresolved.jsonl')
    assert {r['donor_uuid'] for r in excluded} == observed_donors - eligible
    routing = lines(a.proposal / 'layer2/record_disposition.jsonl')
    assert len(routing) == len(expected) and {r['rid'] for r in routing} == expected.keys()
    attachments = defaultdict(set)
    for row in routing:
        record = expected[row['rid']]
        if record['table'] == 'files':
            wanted = root_donors[record['raw']['dataset_uuid']] & eligible
        elif record['table'] == 'portal_files':
            wanted = root_donors[record['raw']['uuid']] & eligible
        else:
            wanted = donors(record['raw']) & eligible
        assert set(row['case_ids']) == wanted
        if not wanted:
            assert row['outcome'] == 'retained_as_support_record' and row['reason']
        for uid in wanted:
            attachments[uid].add(row['rid'])
    for uid, case in cases.items():
        assert set(case['record_ids']) == attachments[uid]
    edges = lines(a.proposal / 'layer2/relationships.jsonl')
    assert Counter((e['from_rid'], e['to_donor']) for e in edges) == Counter(
        (rid, uid) for uid, rids in attachments.items() for rid in rids)
    for edge in edges:
        for evidence in edge['evidence']:
            assert equal(resolve(expected[evidence['record_rid']]['raw'], evidence['pointer']), evidence['value'])
    covered_entries = Counter()
    decision_ids = set()
    expected_units = []
    data_type_counts = Counter()
    value_field_counts = Counter()
    text_candidates = 0
    text_value_matches = 0
    unknown_type_candidates = 0
    decisions = lines(a.proposal / 'layer2/decided.jsonl')
    actual_groups = {}
    for decision in decisions:
        did, uid = decision['decision_id'], decision['case_id']
        assert did not in decision_ids and uid in eligible
        decision_ids.add(did)
        group_key = encoded((uid, decision['source_facet_identity']))
        assert group_key not in actual_groups, 'A source facet was silently split into separate decisions'
        actual_groups[group_key] = {c['entry_pointer'] for c in decision['candidates']}
        record_rid, native = canonical_donors[uid]
        literals = set()
        data_types = set()
        for candidate in decision['candidates']:
            assert candidate['record_rid'] == record_rid
            assert equal(candidate['source'], native['source'])
            entry = resolve(native['raw'], candidate['entry_pointer'])
            assert equal(entry, candidate['raw_entry'])
            field, known = expected_value_field(entry, rules)
            assert candidate['known_data_type'] == known, 'Unknown data_type silently classified'
            assert candidate['data_type'] == entry.get('data_type')
            assert candidate['value_field'] == field, 'Value field does not follow the declared per-type rule'
            if field is None:
                assert candidate['value_pointer'] is None
                assert not candidate['value_present'] and candidate['value'] is None
                unknown_type_candidates += 1
            else:
                assert candidate['value_pointer'] == candidate['entry_pointer'] + '/' + field
                assert equal(candidate['value'], entry.get(field)) and candidate['value_present'] == (field in entry)
            assert candidate['display_term_field'] == 'preferred_term'
            assert equal(candidate['display_term'], entry.get('preferred_term'))
            assert candidate['display_term_present'] == ('preferred_term' in entry)
            assert equal(candidate['concept_code'], entry.get('code'))
            assert equal(candidate['concept_id'], entry.get('concept_id'))
            assert equal(candidate['vocabulary'], entry.get('sab'))
            if field is not None and candidate['value_present']:
                assert not equal(candidate['value'], candidate['display_term']) or entry.get('data_value') == entry.get('preferred_term')
            family = candidate['entry_pointer'].split('/')[2]
            wanted_identity = {k: entry.get(k) for k in rules['source_group_identity_fields']}
            wanted_identity['metadata_family'] = family
            assert equal(wanted_identity, decision['source_facet_identity'])
            covered_entries[(uid, candidate['entry_pointer'])] += 1
            literals.add(encoded((candidate['value_present'], candidate['value'])))
            data_types.add(entry.get('data_type'))
            data_type_counts[entry.get('data_type')] += 1
            value_field_counts[candidate['value_field']] += 1
            if entry.get('data_type') == 'Text':
                text_candidates += 1
                # Fixed independent case: the note body must be the selected literal,
                # never the 'Pathology note' display term.
                assert candidate['value_field'] == 'data_value'
                assert equal(candidate['value'], entry.get('data_value'))
                assert equal(candidate['value'], candidate['raw_entry'].get('data_value'))
                text_value_matches += 1
            if entry.get('data_type') == 'Numeric':
                expected_units.append((did, record_rid, candidate['entry_pointer'], entry.get('units'),
                                       'units' in entry, entry.get('data_value'), entry.get('numeric_operator')))
        assert len(data_types) == 1, 'One decision mixed data types'
        unknown_any = any(not c['known_data_type'] for c in decision['candidates'])
        assert decision['state_basis']['rule_id'] == rules['value_selection']['rule_id']
        assert decision['state_basis']['distinct_literal_count'] == len(literals)
        if unknown_any:
            assert decision['state'] == 'unresolved_unknown_data_type' and decision['selected_value'] is None
        elif decision['state'] == 'single_literal':
            assert len(literals) == 1 and decision['candidates'][0]['value'] not in (None, '')
            assert all(c['known_data_type'] and c['value_present'] and not c['value_is_blank']
                       for c in decision['candidates'])
            assert equal(decision['selected_value'], decision['candidates'][0]['value'])
        else:
            assert decision['state'] in ('multiple_or_missing_literals_unresolved',
                                         'representation_disagreement_not_selected')
            assert decision['selected_value'] is None
    wanted_entries = Counter()
    expected_groups = defaultdict(set)
    for uid in eligible:
        raw = canonical_donors[uid][1]['raw']
        for family in ('organ_donor_data', 'living_donor_data'):
            for i, entry in enumerate(raw.get('metadata', {}).get(family, [])):
                ptr = '/metadata/' + family + '/' + str(i)
                wanted_entries[(uid, ptr)] += 1
                identity = {k: entry.get(k) for k in rules['source_group_identity_fields']}
                identity['metadata_family'] = family
                expected_groups[encoded((uid, identity))].add(ptr)
        assert set(cases[uid]['decision_ids']) == {d['decision_id'] for d in decisions if d['case_id'] == uid}
    assert covered_entries == wanted_entries, 'Clinical entry silently omitted or counted twice'
    assert actual_groups == expected_groups, 'Source-facet candidate set is incomplete'
    actual_units = []
    for unit in lines(a.proposal / 'layer3/unit_annotations.jsonl'):
        actual_units.append((unit['decision_id'], unit['record_rid'], unit['entry_pointer'], unit['unit_raw'],
                             unit['unit_present'], unit['value_raw'], unit['numeric_operator_raw']))
        assert unit['action'] == 'copy_declared_unit_no_conversion' and not unit['cross_source_mapping_applied']
        native = expected[unit['record_rid']]
        assert equal(unit['source'], native['source'])
    assert Counter(map(encoded, actual_units)) == Counter(map(encoded, expected_units))
    file_units = lines(a.proposal / 'layer2/file_units.jsonl')
    expected_addresses = {(s['source_sha256'], s['source_pointer']): (uid, raw, s) for uid, raw, s in file_observations}
    assert len(file_units) == len(file_observations)
    seen_files = set()
    for file in file_units:
        key = (file['source_sha256'], file['source_pointer'])
        assert key not in seen_files
        seen_files.add(key)
        uid, raw, source = expected_addresses[key]
        assert file['dataset_uuid'] == uid and file['rel_path'] == raw['rel_path']
        assert file['request_id'] == source['request_id']
        assert equal(file['size_bytes'], raw.get('size'))
        checksums = {k: raw[k] for k in ('md5_checksum', 'sha256_checksum') if k in raw}
        assert equal(file['declared_checksum_fields'], checksums)
        wanted_checksums = [key.removesuffix('_checksum') + ':' + value for key, value in sorted(checksums.items())
                            if isinstance(value, str) and value]
        assert file['checksum_declared'] == wanted_checksums
        wanted_line = roots[uid]['raw']['hubmap_id'] + ' ' + '/' + raw['rel_path'].lstrip('/')
        assert file['download_address'] == wanted_line
        assert file['how']['manifest_content'] == wanted_line + '\n'
        assert file['access']['level_declared_on_file'] == raw.get('data_access_level')
        assert not file['physical_download_verified'] and file['transfer_test_status'] == 'needs_credentials_not_tested'
        assert file['license_ref'] is None and 'not_resolved' in file['license_status']
    assert seen_files == expected_addresses.keys()
    comparisons = lines(a.proposal / 'layer2/donor_representation_comparisons.jsonl')
    expected_comparisons = set()
    for rid, record in expected.items():
        raw = record['raw']
        embedded = [('/donor', raw['donor'])] if isinstance(raw.get('donor'), dict) else []
        embedded += [('/donors/' + str(i), row) for i, row in enumerate(raw.get('donors', []))]
        for ptr, donor in embedded:
            if donor.get('uuid') in canonical_donors:
                for field in ('metadata', 'mapped_metadata'):
                    expected_comparisons.add((rid, ptr + '/' + field, donor['uuid']))
    assert len(comparisons) == len(expected_comparisons)
    assert {(r['embedded_rid'], r['embedded_pointer'], r['donor_uuid']) for r in comparisons} == expected_comparisons
    disagreeing_donors = set()
    for row in comparisons:
        embedded_parent, field = row['embedded_pointer'].rsplit('/', 1)
        embedded = resolve(expected[row['embedded_rid']]['raw'], embedded_parent)
        dedicated = expected[row['dedicated_rid']]['raw']
        assert row['embedded_field_present'] == (field in embedded)
        assert row['dedicated_field_present'] == (field in dedicated)
        wanted_result = ('not_comparable_field_missing' if field not in embedded or field not in dedicated else
                         'equal' if equal(embedded[field], dedicated[field]) else 'different')
        assert row['result'] == wanted_result
        assert not row['independent_corroboration']
        if field == 'metadata' and wanted_result == 'different':
            disagreeing_donors.add(row['donor_uuid'])
    for decision in decisions:
        if decision['case_id'] in disagreeing_donors:
            assert decision['selected_value'] is None and decision['state'] == 'representation_disagreement_not_selected'
    mappings = read(a.proposal / 'layer3/vocabulary_mappings.json')
    assert mappings['mappings'] == [] and mappings['consumer_visible'] is False
    report = {'mechanical_verification': 'passed', 'native_source_records_read_back': len(expected),
              'schema_rows_verified': schema_rows, 'schema_errors': 0,
              'case_rows_verified': len(cases), 'field_paths_accounted_for': len(field_rows),
              'explicit_relationship_edges_verified': len(edges), 'source_facet_decisions_verified': len(decisions),
              'clinical_entries_verified': sum(covered_entries.values()), 'file_units_verified': len(file_units),
              'unit_annotations_verified': len(actual_units), 'representation_comparisons_verified': len(comparisons),
              'candidate_data_type_counts': dict(data_type_counts),
              'candidate_value_field_counts': dict(value_field_counts),
              'text_candidates_verified': text_candidates, 'text_values_matched_to_data_value': text_value_matches,
              'unknown_data_type_candidates': unknown_type_candidates,
              'value_selection_rule_id': rules['value_selection']['rule_id'],
              'formal_acceptance': False, 'semantic_validator_qualified': False,
              'limitations': ['Same-session independent code path; source facet/extension judgments remain proposals.',
                             'The display term is verified separately from the value and is never substituted for it.',
                             'Applicable L1 accepted states, license and credentialed transfers not verified.']}
    a.output.parent.mkdir(parents=True, exist_ok=True)
    a.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps(report))


if __name__ == '__main__':
    main()
