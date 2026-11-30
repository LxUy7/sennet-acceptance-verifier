#!/usr/bin/env python3
"""Self-test for verify_l2_batch.py.  Builds tiny fixtures and asserts both the
accepting and rejecting branches.  This tests the batch wrapper's own checks;
the heavy independent layer verifiers are exercised against the real artifacts
by verify_l2_batch.py itself."""
import argparse
import hashlib
import json
from pathlib import Path
import tempfile

from verify_l2_batch import (check_hubmap_upstream, check_manifest,
                             check_sennet_l1, check_stability)


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    cases = []

    with tempfile.TemporaryDirectory(prefix='l2-selftest-') as tmp:
        root = Path(tmp)
        product = root / 'product'
        write(product / 'a.jsonl', b'{"a":1}\n')
        write(product / 'b.json', b'{"b":2}\n')
        manifest = root / 'manifest.json'
        manifest.write_text(json.dumps({'files': {
            'a.jsonl': sha(b'{"a":1}\n'), 'b.json': sha(b'{"b":2}\n')}}))
        cases.append({'case': 'manifest_accepts_exact_members',
                      'ok': check_manifest(product, manifest)['ok'] is True})
        write(product / 'a.jsonl', b'{"a":9}\n')
        cases.append({'case': 'manifest_rejects_changed_member',
                      'ok': check_manifest(product, manifest)['ok'] is False})
        write(product / 'a.jsonl', b'{"a":1}\n')
        write(product / 'extra.json', b'{}')
        cases.append({'case': 'manifest_rejects_extra_member',
                      'ok': check_manifest(product, manifest)['ok'] is False})

        l1 = root / 'l1'
        write(l1 / 'requests' / 'page-0000' / 'body.decoded.bin', b'{"hits":{"hits":[]}}')
        l1_manifest = root / 'l1-manifest.json'
        l1_manifest.write_text(json.dumps({'files': {
            'requests/page-0000/body.decoded.bin': sha(b'{"hits":{"hits":[]}}')}}))
        cases.append({'case': 'sennet_l1_accepts_registered_bytes',
                      'ok': check_sennet_l1(l1_manifest, l1)['ok'] is True})
        write(l1 / 'requests' / 'page-0000' / 'body.decoded.bin', b'{"hits":{"hits":[1]}}')
        cases.append({'case': 'sennet_l1_rejects_changed_bytes',
                      'ok': check_sennet_l1(l1_manifest, l1)['ok'] is False})

        upstream = root / 'upstream'
        write(upstream / 'body.decoded.bin', b'{"hits":{"hits":[]}}')
        entries = [{'name': 'pts/X/L1/api/page.json', 'sha': sha(b'{"hits":{"hits":[]}}'),
                    'path': str(upstream / 'body.decoded.bin')}]
        cases.append({'case': 'hubmap_upstream_accepts_registered_json',
                      'ok': check_hubmap_upstream(entries)['ok'] is True})
        bad = [{'name': 'pts/X/L1/api/page.json', 'sha': '0' * 64,
                'path': str(upstream / 'body.decoded.bin')}]
        cases.append({'case': 'hubmap_upstream_rejects_wrong_sha',
                      'ok': check_hubmap_upstream(bad)['ok'] is False})

        stability = root / 'stability.json'
        stability.write_text(json.dumps({
            'status': 'passed', 'original_proposal_unchanged': True,
            'checks': [
                {'check': 'rebuild-1', 'status': 'passed'},
                {'check': 'rebuild-2', 'status': 'passed'},
                {'check': 'raw_value_corruption', 'status': 'detected'},
                {'check': 'silent_record_omission', 'status': 'detected'},
                {'check': 'unit_conversion_corruption', 'status': 'detected'},
            ]}))
        cases.append({'case': 'stability_accepts_complete_evidence',
                      'ok': check_stability({'x': stability})['ok'] is True})
        stability.write_text(json.dumps({
            'status': 'passed', 'original_proposal_unchanged': True,
            'checks': [{'check': 'rebuild-1', 'status': 'passed'}]}))
        cases.append({'case': 'stability_rejects_incomplete_evidence',
                      'ok': check_stability({'x': stability})['ok'] is False})

    results = {'schema': 'ptkb/l2-batch-selftest/1', 'cases': cases,
               'passed': sum(1 for case in cases if case['ok']), 'total': len(cases),
               'ok': all(case['ok'] for case in cases)}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(results, ensure_ascii=False, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'ok': results['ok'], 'passed': f"{results['passed']}/{results['total']}"}))
    return 0 if results['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())