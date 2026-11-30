#!/usr/bin/env python3
"""Independently re-read native L1 to verify SenNet L2/L3 development proposals.

Does not import the builder. A successful result is mechanical verification,
not semantic adjudication, held-out qualification or formal acceptance.

Memory boundary: L1 originals are re-read page by page into a temporary SQLite
store; proposal JSONL is validated and compared line by line. Only compact
dataset projections, Source records, the attachment map and (for the subset)
its file-unit locator index are held in memory.
"""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile

from jsonschema import Draft202012Validator

from sennet_value_selection import VALUE_SELECTION_RULE_ID


def read(path):
    return json.loads(path.read_bytes())


def encoded(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True, allow_nan=False)


def equal(left, right):
    return encoded(left) == encoded(right)


def pointer(value):
    return str(value).replace('~', '~0').replace('/', '~1')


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
            yield from leaf_paths(child, path + '/' + pointer(key))
    elif isinstance(value, list) and value:
        for child in value:
            yield from leaf_paths(child, path + '/*')
    else:
        yield path, value


def source_ids(raw):
    if raw.get('entity_type') == 'Source':
        return {raw['uuid']}
    found = {s['uuid'] for s in raw.get('sources', []) if isinstance(s, dict) and s.get('uuid')}
    if isinstance(raw.get('source'), dict) and raw['source'].get('uuid'):
        found.add(raw['source']['uuid'])
    return found


def iter_jsonl(path):
    with path.open('rb') as f:
        for line in f:
            yield json.loads(line)


def count_jsonl(path):
    n = 0
    with path.open('rb') as f:
        for _ in f:
            n += 1
    return n


def open_store(path):
    db = sqlite3.connect(str(path))
    db.isolation_level = None
    db.execute('PRAGMA journal_mode=OFF')
    db.execute('PRAGMA synchronous=OFF')
    db.execute('PRAGMA temp_store=FILE')
    db.execute('PRAGMA cache_size=-65536')
    db.execute('''CREATE TABLE records (
        rid TEXT PRIMARY KEY,
        table_name TEXT NOT NULL,
        dataset_uuid TEXT,
        raw TEXT NOT NULL,
        sha TEXT NOT NULL,
        source_pointer TEXT NOT NULL,
        request_id TEXT NOT NULL)''')
    db.execute('CREATE INDEX records_by_dataset ON records(table_name, dataset_uuid)')
    db.execute('CREATE TABLE routing (rid TEXT PRIMARY KEY, case_ids TEXT NOT NULL, outcome TEXT, reason TEXT)')
    db.execute('CREATE TABLE subset_ds (uuid TEXT PRIMARY KEY)')
    db.execute('CREATE TABLE prop_edges (from_rid TEXT, to_donor TEXT, PRIMARY KEY (from_rid, to_donor))')
    db.execute('CREATE TABLE exp_edges (from_rid TEXT, to_donor TEXT, PRIMARY KEY (from_rid, to_donor))')
    return db


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--run', type=Path, required=True)
    p.add_argument('--proposal', type=Path, required=True)
    p.add_argument('--subset', type=str, required=True)
    p.add_argument('--output', type=Path, required=True)
    a = p.parse_args()
    proposal = a.proposal / a.subset
    schema = read(proposal / 'layer2/schema.json')
    Draft202012Validator.check_schema(schema)
    schema_rows = 0
    for filename, name in [('layer2/records.jsonl', 'record'), ('layer2/label.jsonl', 'case'),
                           ('layer2/decided.jsonl', 'decision'), ('layer2/file_units.jsonl', 'file_unit'),
                           ('layer3/unit_annotations.jsonl', 'unit_annotation'),
                           ('layer2/component_relations.jsonl', 'component_relation')]:
        if not (proposal / filename).exists():
            continue
        validator = Draft202012Validator({**schema, '$ref': '#/$defs/' + name})
        for row in iter_jsonl(proposal / filename):
            validator.validate(row)
            schema_rows += 1

    rules = read(proposal / 'rules/build_rules.json')
    subset_def = rules['modality_subsets'][a.subset]
    image_subsets = set(rules['pure_omics_association']['image_subsets'])
    image_ext = set(rules['image_extension_candidates'])

    a.output.parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix='.verify-store-', dir=str(a.output.parent)))
    db = open_store(work / 'expected.sqlite')
    try:
        # --- Re-derive records from L1 originals, page by page. ---
        expected_count = 0
        field_counts, field_types, field_nonblank = Counter(), defaultdict(Counter), Counter()
        roots_meta = {}
        source_records = {}
        analytes_by_dataset = defaultdict(set)
        image_datasets = set()
        db.execute('BEGIN')
        pages = 0
        for folder in (a.run / 'requests').iterdir():
            if not (folder / 'result.json').exists():
                continue
            meta = read(folder / 'result.json')
            raw_bytes = (folder / 'body.decoded.bin').read_bytes()
            sha = hashlib.sha256(raw_bytes).hexdigest()
            assert sha == meta['decoded_sha256'] and meta['http_status'] == 200
            if folder.name.startswith('end-observation-page-'):
                continue
            if folder.name.startswith('datasets-page-'):
                table = 'datasets'
            elif folder.name.startswith('sources-page-'):
                table = 'sources'
            elif folder.name.startswith('samples-page-'):
                table = 'samples'
            elif folder.name.startswith('files-page-'):
                table = 'files'
            else:
                raise ValueError('Unknown collection role: ' + folder.name)
            envelope = json.loads(raw_bytes)
            rows = []
            for ordinal, hit in enumerate(envelope['hits']['hits']):
                raw = hit['_source']
                uid = raw['file_uuid'] if table == 'files' else raw['uuid']
                rid = f'sennet:{table}:{uid}'
                dataset_uuid = raw.get('dataset_uuid') if table == 'files' else None
                rows.append((rid, table, dataset_uuid, json.dumps(raw, ensure_ascii=False, sort_keys=True,
                                                                  separators=(',', ':')),
                             sha, f'/hits/hits/{ordinal}/_source', meta['id']))
                expected_count += 1
                typ = 'File' if table == 'files' else raw.get('entity_type', 'Unknown')
                for path, value in leaf_paths(raw):
                    key = (table, typ, path)
                    field_counts[key] += 1
                    field_types[key][type(value).__name__] += 1
                    field_nonblank[key] += value is not None and value != '' and value != [] and value != {}
                if table == 'datasets':
                    roots_meta[uid] = {'rid': rid, 'source_ids': source_ids(raw),
                                       'dataset_type': raw.get('dataset_type'),
                                       'dataset_category': raw.get('dataset_category'),
                                       'immediate_ancestors': [
                                           {'entity_type': anc.get('entity_type'), 'uuid': anc.get('uuid')}
                                           for anc in (raw.get('immediate_ancestors') or [])
                                           if isinstance(anc, dict)]}
                elif table == 'sources':
                    source_records[uid] = (rid, raw)
                elif table == 'files':
                    duid = raw.get('dataset_uuid')
                    if duid:
                        analytes_by_dataset[duid].add(raw.get('analyte_class'))
                        if Path(raw.get('rel_path') or '').suffix.lower() in image_ext:
                            image_datasets.add(duid)
            db.executemany('INSERT INTO records VALUES (?,?,?,?,?,?,?)', rows)
            pages += 1
            if pages % 20 == 0:
                db.commit()
                db.execute('BEGIN')
        db.commit()

        # --- Proposal records: count, uniqueness, raw and locator equality. ---
        records_seen = set()
        records_rows = 0
        for record in iter_jsonl(proposal / 'layer2/records.jsonl'):
            rid = record['rid']
            assert rid not in records_seen, 'Repeated proposal record ID'
            records_seen.add(rid)
            row = db.execute('SELECT raw, sha, source_pointer, request_id FROM records WHERE rid=?',
                             (rid,)).fetchone()
            assert row is not None, 'Proposal record not found in L1: ' + rid
            raw_text, sha, src_ptr, request_id = row
            wanted = {'source_sha256': sha, 'source_pointer': src_ptr, 'request_id': request_id}
            assert equal(record['raw'], json.loads(raw_text)), 'Raw record value changed'
            assert equal(record['source'], wanted), 'Raw record locator changed'
            assert record['upstream_acceptance'] == 'not_verified_accepted'
            records_rows += 1
        assert records_rows == expected_count and len(records_seen) == expected_count, \
            'Record count mismatch or silent omission/extra record'
        del records_seen

        # --- Field disposition re-derivation. ---
        field_rows = list(iter_jsonl(proposal / 'layer2/field_disposition.jsonl'))
        assert len(field_rows) == len(field_counts), 'Field coverage denominator mismatch'
        assert {(r['table'], r['entity_type'], r['field_path']) for r in field_rows} == set(field_counts)
        for row in field_rows:
            key = (row['table'], row['entity_type'], row['field_path'])
            assert row['observations'] == field_counts[key]
            assert equal(row['types'], field_types[key])
            assert row['nonblank_observations'] == field_nonblank[key]

        # --- Dataset -> donor, subset roots. ---
        root_donors = {uid: meta['source_ids'] for uid, meta in roots_meta.items()}
        subset_types = set(subset_def['dataset_types'])
        split = rules.get('analyte_class_split', {})
        subset_root = {uid for uid, meta in roots_meta.items()
                       if meta['dataset_type'] in subset_types or meta['dataset_type'] in split}
        for uid in list(subset_root):
            dt = roots_meta[uid]['dataset_type']
            if dt not in split:
                continue
            wanted = {k for k, v in split[dt].items() if v == a.subset}
            if not (analytes_by_dataset.get(uid, set()) & wanted):
                subset_root.discard(uid)

        db.executemany('INSERT INTO subset_ds VALUES (?)', [(uid,) for uid in subset_root])

        # --- Subset files: expected file-unit locators and image evidence. ---
        evidence_by_donor = defaultdict(list)
        by_locator = {}
        expected_units = 0
        for duid, raw_text, sha, src_ptr in db.execute(
                "SELECT r.dataset_uuid, r.raw, r.sha, r.source_pointer FROM records r"
                " JOIN subset_ds s ON r.dataset_uuid = s.uuid"
                " WHERE r.table_name='files' ORDER BY r.rid"):
            raw = json.loads(raw_text)
            rel = raw.get('rel_path') or ''
            if Path(rel).suffix.lower() in image_ext:
                for donor in root_donors[duid]:
                    evidence_by_donor[donor].append((duid, rel, sha, src_ptr))
            key = (sha, src_ptr)
            assert key not in by_locator, 'Ambiguous L1 locator among file units'
            checksums = {k: raw[k] for k in ('md5_checksum', 'sha256_checksum') if k in raw}
            by_locator[key] = (duid, rel, raw.get('size'),
                               [k.removesuffix('_checksum') + ':' + v
                                for k, v in sorted(checksums.items())
                                if isinstance(v, str) and v],
                               raw.get('data_access_level'))
            expected_units += 1

        subset_donors = set().union(*(root_donors[uid] for uid in subset_root)) if subset_root else set()
        if a.subset in image_subsets:
            eligible = set(evidence_by_donor)
        else:
            image_donors = set()
            for img_sub in image_subsets:
                img_types = set(rules['modality_subsets'][img_sub]['dataset_types'])
                for uid, meta in roots_meta.items():
                    if meta['dataset_type'] in img_types and uid in image_datasets:
                        image_donors |= root_donors[uid]
            eligible = subset_donors & image_donors

        # --- Case table verification. ---
        cases_list = list(iter_jsonl(proposal / 'layer2/label.jsonl'))
        cases = {row['case_id']: row for row in cases_list}
        assert len(cases_list) == len(cases) and set(cases) == eligible
        for uid, case in cases.items():
            assert case['identity_kind'] == 'upstream_Source_not_asserted_patient'
            assert set(case['dataset_ids']) == {k for k, ids in root_donors.items() if uid in ids}
            observed = [(e['dataset_uuid'], e['rel_path'], e['source_sha256'], e['source_pointer'])
                        for e in case['image_evidence']]
            assert sorted(observed) == sorted(evidence_by_donor[uid])
            assert not case['formal_acceptance']

        exclusions = list(iter_jsonl(proposal / 'layer2/eligibility_unresolved.jsonl'))
        assert {r['source_uuid'] for r in exclusions} == subset_donors - eligible

        # --- Record disposition and relationships. ---
        db.execute('BEGIN')
        routing_count = 0
        for row in iter_jsonl(proposal / 'layer2/record_disposition.jsonl'):
            db.execute('INSERT INTO routing VALUES (?,?,?,?)',
                       (row['rid'], json.dumps(row['case_ids'], ensure_ascii=False),
                        row['outcome'], row['reason']))
            routing_count += 1
        db.commit()
        assert routing_count == expected_count
        stored_routing = db.execute('SELECT COUNT(*) FROM routing').fetchone()[0]
        assert stored_routing == expected_count, 'Routing rows repeated or missing'

        attachments = defaultdict(set)
        for rid, table, dataset_uuid, raw_text in db.execute(
                'SELECT rid, table_name, dataset_uuid, raw FROM records ORDER BY rid'):
            raw = json.loads(raw_text)
            if table == 'files' and dataset_uuid in root_donors:
                wanted = root_donors[dataset_uuid]
            else:
                wanted = source_ids(raw)
            wanted = wanted & eligible
            row = db.execute('SELECT case_ids, outcome, reason FROM routing WHERE rid=?', (rid,)).fetchone()
            assert row is not None, 'Routing row missing for ' + rid
            assert set(json.loads(row[0])) == wanted
            if not wanted:
                assert row[1] == 'retained_as_support_record' and row[2]
            for uid in wanted:
                attachments[uid].add(rid)
        for uid, case in cases.items():
            assert set(case['record_ids']) == attachments[uid]

        db.execute('BEGIN')
        prop_edge_rows = 0
        for edge in iter_jsonl(proposal / 'layer2/relationships.jsonl'):
            db.execute('INSERT OR IGNORE INTO prop_edges VALUES (?,?)', (edge['from_rid'], edge['to_donor']))
            prop_edge_rows += 1
        db.commit()
        assert prop_edge_rows == db.execute('SELECT COUNT(*) FROM prop_edges').fetchone()[0], \
            'Repeated relationship edge'
        db.execute('BEGIN')
        for uid, rids in attachments.items():
            db.executemany('INSERT INTO exp_edges VALUES (?,?)', [(rid, uid) for rid in rids])
        db.commit()
        expected_edges = db.execute('SELECT COUNT(*) FROM exp_edges').fetchone()[0]
        missing = db.execute('SELECT COUNT(*) FROM (SELECT * FROM exp_edges EXCEPT SELECT * FROM prop_edges)').fetchone()[0]
        extra = db.execute('SELECT COUNT(*) FROM (SELECT * FROM prop_edges EXCEPT SELECT * FROM exp_edges)').fetchone()[0]
        assert prop_edge_rows == expected_edges and missing == 0 and extra == 0
        relationships_edges = prop_edge_rows

        # --- File units verification. ---
        file_units_seen = set()
        file_units_rows = 0
        for fu in iter_jsonl(proposal / 'layer2/file_units.jsonl'):
            key = (fu['source_sha256'], fu['source_pointer'])
            assert key not in file_units_seen
            file_units_seen.add(key)
            wanted = by_locator.get(key)
            assert wanted is not None, 'File unit has no matching L1 file'
            duid, rel, size, checksums, access = wanted
            assert fu['dataset_uuid'] == duid and fu['rel_path'] == rel
            assert equal(fu['size_bytes'], size)
            assert equal(fu['checksum_declared'], checksums)
            assert fu['access']['level_declared_on_file'] == access
            assert not fu['download_url'] and fu['transfer_test_status'] == 'needs_credentials_not_tested'
            file_units_rows += 1
        assert file_units_rows == expected_units, 'File unit count mismatch'
        del by_locator

        # --- Component relations verification. ---
        component_rows = list(iter_jsonl(proposal / 'layer2/component_relations.jsonl'))
        expected_components = {}
        for uid in subset_root:
            meta = roots_meta[uid]
            cat = meta['dataset_category']
            if cat not in ('component', 'codcc-processed'):
                continue
            parent_uuid = None
            for anc in meta['immediate_ancestors']:
                if anc.get('entity_type') == 'Dataset' and anc.get('uuid') in roots_meta:
                    parent_uuid = anc['uuid']
                    break
            expected_components[uid] = (cat, parent_uuid)
        assert {r['child_dataset_uuid'] for r in component_rows} == set(expected_components)
        for row in component_rows:
            cat, parent = expected_components[row['child_dataset_uuid']]
            assert row['category'] == cat
            assert row['parent_dataset_uuid'] == parent and row['parent_resolved'] == (parent is not None)
            assert row['relation'] == ('is_component_of' if cat == 'component' else 'is_codcc_processed_from')

        # --- Facet value decisions verification. ---
        decisions = list(iter_jsonl(proposal / 'layer2/decided.jsonl'))
        covered, expected_groups = Counter(), defaultdict(set)
        for uid in sorted(eligible):
            if uid not in source_records:
                continue
            raw = source_records[uid][1]
            for family in ('organ_donor_data', 'living_donor_data'):
                for i, entry in enumerate(raw.get('metadata', {}).get(family, [])):
                    if not isinstance(entry, dict):
                        continue
                    ptr = '/metadata/' + family + '/' + str(i)
                    covered[(uid, ptr)] += 1
                    identity = {k: entry.get(k) for k in rules['source_group_identity_fields']}
                    identity['metadata_family'] = family
                    expected_groups[encoded((uid, identity))].add(ptr)
        decision_ids = set()
        actual_groups = {}
        for decision in decisions:
            did, uid = decision['decision_id'], decision['case_id']
            assert did not in decision_ids and uid in eligible
            decision_ids.add(did)
            group_key = encoded((uid, decision['source_facet_identity']))
            assert group_key not in actual_groups
            actual_groups[group_key] = {c['entry_pointer'] for c in decision['candidates']}
            record_rid, native = source_records[uid]
            literals = set()
            for candidate in decision['candidates']:
                assert candidate['record_rid'] == record_rid
                entry = resolve(native, candidate['entry_pointer'])
                assert equal(entry, candidate['raw_entry'])
                data_type = entry.get('data_type')
                known = data_type in rules['value_selection']['fields']
                assert candidate['known_data_type'] == known
                assert candidate['data_type'] == data_type
                if known:
                    assert candidate['value_field'] == rules['value_selection']['fields'][data_type]['value_field']
                    assert equal(candidate['value'], entry.get('data_value'))
                else:
                    assert candidate['value_field'] is None and candidate['value'] is None
                assert candidate['display_term'] == entry.get('preferred_term')
                literals.add(encoded((candidate['value_present'], candidate['value'])))
            assert decision['state_basis']['distinct_literal_count'] == len(literals)
            if decision['state'] == 'single_literal':
                assert len(literals) == 1 and equal(decision['selected_value'], decision['candidates'][0]['value'])
            else:
                assert decision['selected_value'] is None
            assert set(cases[uid]['decision_ids']) == {d['decision_id'] for d in decisions if d['case_id'] == uid}
        assert covered == Counter({(uid, ptr): 1 for (uid, ptr) in covered})
        assert actual_groups == expected_groups

        # --- Unit annotations: one per Numeric facet entry among eligible donors. ---
        unit_annotations = count_jsonl(proposal / 'layer3/unit_annotations.jsonl')
        numeric_entries = 0
        for uid in sorted(eligible):
            if uid not in source_records:
                continue
            metadata = source_records[uid][1].get('metadata') or {}
            for family in ('organ_donor_data', 'living_donor_data'):
                for entry in metadata.get(family, []):
                    if isinstance(entry, dict) and entry.get('data_type') == 'Numeric':
                        numeric_entries += 1
        assert unit_annotations == numeric_entries

        mappings = read(proposal / 'layer3/vocabulary_mappings.json')
        assert mappings['mappings'] == [] and mappings['consumer_visible'] is False

        report = {'mechanical_verification': 'passed', 'subset': a.subset,
                  'native_source_records_read_back': expected_count,
                  'schema_rows_verified': schema_rows, 'schema_errors': 0,
                  'case_rows_verified': len(cases), 'field_paths_accounted_for': len(field_rows),
                  'explicit_relationship_edges_verified': relationships_edges,
                  'source_facet_decisions_verified': len(decisions),
                  'file_units_verified': file_units_rows,
                  'unit_annotations_verified': unit_annotations,
                  'component_relations_verified': len(component_rows),
                  'value_selection_rule_id': VALUE_SELECTION_RULE_ID,
                  'formal_acceptance': False, 'semantic_validator_qualified': False,
                  'limitations': ['Same-session independent code path; modality/extension judgments remain proposals.',
                                  'Applicable L1 accepted states, license and credentialed transfers not verified.']}
        a.output.parent.mkdir(parents=True, exist_ok=True)
        a.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
        print(json.dumps(report))
    finally:
        db.close()
        shutil.rmtree(work, ignore_errors=True)


if __name__ == '__main__':
    main()