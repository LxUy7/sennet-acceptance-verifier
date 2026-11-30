#!/usr/bin/env python3
"""Self-test for verify_paper_line.py.

Builds synthetic fixtures, applies one mutation per case, and records whether
the verifier accepts the clean set and rejects every mutation.
"""
import hashlib
import json
import shutil
import tempfile
from pathlib import Path

import fitz
import openpyxl

from verify_paper_line import verify


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def make_pdf(path, text='Reporting Summary\nSynthetic article'):
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), text)
    doc.save(str(path))
    doc.close()


def make_xlsx(path, sheet='Table S1', title='Table S1. Synthetic table'):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet
    ws.append([title])
    ws.append(['Tissue', 'Type'])
    wb.save(str(path))


def build_fixture(root):
    root = Path(root)
    (root / 'fulltext').mkdir(parents=True)
    (root / 'supplements').mkdir(parents=True)
    make_pdf(root / 'fulltext' / 'article.pdf',
             'Synthetic Senescent Article\ndoi:10.1038/s41588-025-02314-y')
    make_pdf(root / 'supplements' / '41588_2025_2314_MOESM1_ESM.pdf')
    make_xlsx(root / 'supplements' / '41588_2025_2314_MOESM2_ESM.xlsx')
    scope = {
        'scope_id': 'selftest', 'object_id': 'PTS-SELFTEST',
        'papers': [{
            'doi': '10.1038/s41588-025-02314-y',
            'title': 'Synthetic Senescent Article',
            'si_files_found': 2,
            'fulltext': {'path': 'fulltext/article.pdf',
                         'sha256': sha256(root / 'fulltext' / 'article.pdf')},
            'supplements': [
                {'path': 'supplements/41588_2025_2314_MOESM1_ESM.pdf',
                 'sha256': sha256(root / 'supplements' / '41588_2025_2314_MOESM1_ESM.pdf'),
                 'url': 'https://static-content.springer.com/esm/art%3A10.1038%2Fs41588-025-02314-y/x.pdf'},
                {'path': 'supplements/41588_2025_2314_MOESM2_ESM.xlsx',
                 'sha256': sha256(root / 'supplements' / '41588_2025_2314_MOESM2_ESM.xlsx'),
                 'url': 'https://static-content.springer.com/esm/art%3A10.1038%2Fs41588-025-02314-y/x.xlsx'},
            ],
        }],
    }
    return scope


def fresh_copy(src, dst):
    shutil.copytree(src, dst)
    return build_fixture(dst)


def run_case(name, mutate):
    with tempfile.TemporaryDirectory() as td:
        root = Path(td) / 'base'
        root.mkdir()
        scope = build_fixture(root)
        mutate(root, scope)
        result = verify(scope, root)
        return {'case': name, 'expected_ok': name == 'clean',
                'actual_ok': result['ok'],
                'failures': sorted({f for r in result['rows']
                                    for f in r.get('failures', [])})}


def mutate_clean(root, scope):
    pass


def mutate_tamper(root, scope):
    p = root / 'supplements' / '41588_2025_2314_MOESM1_ESM.pdf'
    b = bytearray(p.read_bytes())
    b[-1] ^= 0xFF
    p.write_bytes(bytes(b))


def mutate_wrong_name(root, scope):
    p = root / 'supplements' / '41588_2025_2314_MOESM1_ESM.pdf'
    p.rename(root / 'supplements' / 'other-paper.pdf')
    scope['papers'][0]['supplements'][0]['path'] = 'supplements/other-paper.pdf'


def mutate_wrong_sheet(root, scope):
    p = root / 'supplements' / '41588_2025_2314_MOESM2_ESM.xlsx'
    make_xlsx(p, sheet='Sheet1', title='not a supplementary table')


def mutate_pdf_no_marker(root, scope):
    p = root / 'supplements' / '41588_2025_2314_MOESM1_ESM.pdf'
    make_pdf(p, 'Some other document')
    scope['papers'][0]['supplements'][0]['sha256'] = sha256(p)


def mutate_fulltext_identity(root, scope):
    p = root / 'fulltext' / 'article.pdf'
    make_pdf(p, 'Unrelated Article\ndoi:10.1000/other')
    scope['papers'][0]['fulltext']['sha256'] = sha256(p)


def mutate_missing(root, scope):
    (root / 'supplements' / '41588_2025_2314_MOESM2_ESM.xlsx').unlink()


CASES = [
    ('clean', mutate_clean),
    ('tampered_supplement_byte', mutate_tamper),
    ('wrong_supplement_filename', mutate_wrong_name),
    ('wrong_xlsx_sheet', mutate_wrong_sheet),
    ('pdf_without_reporting_summary', mutate_pdf_no_marker),
    ('fulltext_identity_mismatch', mutate_fulltext_identity),
    ('missing_supplement', mutate_missing),
]


def main():
    results = [run_case(name, fn) for name, fn in CASES]
    passed = all(r['expected_ok'] == r['actual_ok'] for r in results)
    out = {'selftest': 'sennet-paper-line-selftest/1', 'passed': passed,
           'cases': results}
    Path('selftest_results.json').write_text(
        json.dumps(out, ensure_ascii=False, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'passed': passed,
                      'cases': [{'case': r['case'], 'ok': r['expected_ok'] == r['actual_ok']}
                                for r in results]}, ensure_ascii=False))
    raise SystemExit(0 if passed else 1)


if __name__ == '__main__':
    main()