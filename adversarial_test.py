#!/usr/bin/env python3
"""Adversarial test for verify_paper_line.py.

Each case attempts a specific way to make a wrong or tampered supplement look
acceptable.  Cases the verifier rejects are passes for the test; cases it
accepts are listed as residual risks with the reason the acceptance still
stands (the frozen scope pins both the publisher URL and the sha256).
"""
import hashlib
import json
import shutil
import tempfile
from pathlib import Path

from verify_paper_line import verify
from selftest_run import build_fixture, make_pdf, make_xlsx, sha256


def case(name, mutate, expect_ok, residual_risk=None):
    with tempfile.TemporaryDirectory() as td:
        root = Path(td) / 'base'
        root.mkdir()
        scope = build_fixture(root)
        mutate(root, scope)
        result = verify(scope, root)
        return {'case': name, 'expected_ok': expect_ok,
                'actual_ok': result['ok'],
                'agrees': result['ok'] == expect_ok,
                'residual_risk': residual_risk,
                'failures': sorted({f for r in result['rows']
                                    for f in r.get('failures', [])})}


def host_suffix_spoof(root, scope):
    scope['papers'][0]['supplements'][0]['url'] = (
        'https://static-content.springer.com.evil.example/'
        'art%3A10.1038%2Fs41588-025-02314-y/x.pdf')


def doi_in_query_only(root, scope):
    scope['papers'][0]['supplements'][0]['url'] = (
        'https://static-content.springer.com/x.pdf?doi=10.1038%2Fs41588-025-02314-y')


def sheet_table_s10(root, scope):
    p = root / 'supplements' / '41588_2025_2314_MOESM2_ESM.xlsx'
    make_xlsx(p, sheet='Table S10', title='Table S10. Different table')
    scope['papers'][0]['supplements'][1]['sha256'] = sha256(p)


def filename_token_embedded(root, scope):
    old = root / 'supplements' / '41588_2025_2314_MOESM1_ESM.pdf'
    new = root / 'supplements' / 'x41588_2025_2314.pdf'
    old.rename(new)
    scope['papers'][0]['supplements'][0]['path'] = 'supplements/x41588_2025_2314.pdf'


def duplicate_path(root, scope):
    supps = scope['papers'][0]['supplements']
    supps[1]['path'] = supps[0]['path']
    supps[1]['sha256'] = supps[0]['sha256']
    supps[1]['url'] = supps[0]['url']


def same_size_xlsx_corruption(root, scope):
    p = root / 'supplements' / '41588_2025_2314_MOESM2_ESM.xlsx'
    b = bytearray(p.read_bytes())
    # Corrupt the central directory signature without changing the size.
    idx = b.find(b'PK\x01\x02')
    b[idx + 2] ^= 0xFF
    p.write_bytes(bytes(b))
    scope['papers'][0]['supplements'][1]['sha256'] = sha256(p)


def wrong_paper_same_filename(root, scope):
    p = root / 'supplements' / '41588_2025_2314_MOESM1_ESM.pdf'
    make_pdf(p, 'Reporting Summary\nA different article')
    scope['papers'][0]['supplements'][0]['sha256'] = sha256(p)


CASES = [
    ('host_suffix_spoof', host_suffix_spoof, False, None),
    ('doi_in_query_only', doi_in_query_only, False, None),
    ('sheet_table_s10', sheet_table_s10, False, None),
    ('filename_token_embedded', filename_token_embedded, False, None),
    ('duplicate_path', duplicate_path, False, None),
    ('same_size_xlsx_corruption', same_size_xlsx_corruption, False, None),
    ('wrong_paper_same_filename', wrong_paper_same_filename, True,
     'Verifier accepts a same-named Reporting Summary from another paper; '
     'identity still rests on the frozen scope URL plus sha256, which this '
     'case had to rewrite. Scope sha256 is recorded in the acceptance record.'),
]


def main():
    results = [case(*c) for c in CASES]
    passed = all(r['agrees'] for r in results)
    out = {'adversarial': 'sennet-paper-line-adversarial/1', 'passed': passed,
           'cases': results}
    Path('adversarial_results.json').write_text(
        json.dumps(out, ensure_ascii=False, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'passed': passed,
                      'cases': [{'case': r['case'], 'agrees': r['agrees']}
                                for r in results]}, ensure_ascii=False))
    raise SystemExit(0 if passed else 1)


if __name__ == '__main__':
    main()