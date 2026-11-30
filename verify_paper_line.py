#!/usr/bin/env python3
"""SenNet R4-7 paper-line verifier.

Checks that the frozen paper scope's full texts and supplements are present,
byte-identical to the declared sha256, and that each supplement is
attributable to its paper (filename token, publisher URL, file type and
expected structural content).  This verifier judges storage identity and
attribution, not scientific content.

Usage:
  verify_paper_line.py --scope paper_scope.json --run-dir . --out result.json
"""
import argparse
import hashlib
import json
import re
import zipfile
from pathlib import Path
from urllib.parse import unquote, urlparse


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def read_pdf_text(path):
    from pypdf import PdfReader
    reader = PdfReader(str(path))
    pages = [p.extract_text() or '' for p in reader.pages]
    return len(pages), '\n'.join(pages)


def read_xlsx(path):
    import openpyxl
    wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
    sheets = wb.sheetnames
    first = []
    if sheets:
        ws = wb[sheets[0]]
        for i, row in enumerate(ws.iter_rows(values_only=True)):
            first.append(row)
            if i >= 2:
                break
    wb.close()
    return sheets, first


def article_token(doi):
    # 10.1038/s41588-025-02314-y -> 41588_2025_2314
    m = re.match(r'^10\.\d{4,9}/s?(\d+)-(\d{2,4})-(\d+)-', doi)
    if not m:
        return None
    journal, year, number = m.groups()
    if len(year) == 3:
        year = '20' + year[-2:]
    return f'{journal}_{year}_{int(number)}'


def check_fulltext(paper, base):
    ft = paper['fulltext']
    path = base / ft['path']
    row = {'kind': 'fulltext', 'paper': paper['title'], 'path': str(path),
           'expected_sha256': ft['sha256'], 'exists': path.exists()}
    if not path.exists():
        row['ok'] = False
        row['failures'] = ['file_missing']
        return row
    row['actual_sha256'] = sha256(path)
    failures = []
    if row['actual_sha256'] != ft['sha256']:
        failures.append('sha256_mismatch')
    raw = path.read_bytes()
    suffix = path.suffix.lower()
    if suffix == '.pdf':
        if not raw.startswith(b'%PDF-'):
            failures.append('pdf_magic_missing')
    elif suffix in ('.xml',):
        if not raw.lstrip().startswith(b'<'):
            failures.append('xml_magic_missing')
    elif suffix in ('.html', '.htm'):
        head = raw[:4096].lower()
        if b'<html' not in head and b'<!doctype html' not in head:
            failures.append('html_magic_missing')
    # The full text must mention its own DOI or title.
    text = raw.decode('utf-8', 'ignore') if suffix not in ('.pdf',) else ''
    if suffix == '.pdf':
        try:
            _, text = read_pdf_text(path)
        except Exception as exc:
            failures.append(f'pdf_unreadable:{type(exc).__name__}')
    doi = paper['doi'].lower()
    title_words = [w for w in re.findall(r'[A-Za-z]{4,}', paper['title'].lower())][:4]
    if doi not in text.lower() and not all(w in text.lower() for w in title_words):
        failures.append('identity_text_not_found')
    row['ok'] = not failures
    row['failures'] = failures
    return row


def check_supplement(paper, supp, base):
    path = base / supp['path']
    row = {'kind': 'supplement', 'paper': paper['title'], 'path': str(path),
           'expected_sha256': supp['sha256'], 'exists': path.exists()}
    if not path.exists():
        row['ok'] = False
        row['failures'] = ['file_missing']
        return row
    row['actual_sha256'] = sha256(path)
    failures = []
    if row['actual_sha256'] != supp['sha256']:
        failures.append('sha256_mismatch')
    name = path.name
    token = article_token(paper['doi'])
    if token and not re.match(r'^' + re.escape(token) + r'(_|$)', name):
        failures.append('filename_article_token_mismatch')
    url = supp.get('url', '')
    parsed = urlparse(url)
    if parsed.hostname != 'static-content.springer.com':
        failures.append('unexpected_supplement_host')
    if paper['doi'] not in unquote(parsed.path):
        failures.append('url_doi_mismatch')
    suffix = path.suffix.lower()
    if suffix == '.pdf':
        if not path.read_bytes().startswith(b'%PDF-'):
            failures.append('pdf_magic_missing')
        try:
            pages, text = read_pdf_text(path)
            row['pages'] = pages
            if 'Reporting Summary' not in text:
                failures.append('reporting_summary_marker_missing')
            if pages < 1:
                failures.append('empty_pdf')
        except Exception as exc:
            failures.append(f'pdf_unreadable:{type(exc).__name__}')
    elif suffix == '.xlsx':
        try:
            if not zipfile.is_zipfile(path):
                failures.append('xlsx_not_zip')
            sheets, first = read_xlsx(path)
            row['sheets'] = sheets
            row['first_cell'] = first[0][0] if first and first[0] else None
            if not any(re.match(r'^Table S1(\.|$)', s, re.I) for s in sheets):
                failures.append('table_s1_sheet_missing')
            if not (first and isinstance(first[0][0], str) and 'Table S1' in first[0][0]):
                failures.append('table_s1_title_missing')
        except Exception as exc:
            failures.append(f'xlsx_unreadable:{type(exc).__name__}')
    else:
        failures.append(f'unexpected_supplement_type:{suffix}')
    row['ok'] = not failures
    row['failures'] = failures
    return row


def verify(scope, base):
    base = Path(base)
    rows = []
    for paper in scope['papers']:
        rows.append(check_fulltext(paper, base))
        supps = paper.get('supplements', [])
        paths = [s['path'] for s in supps]
        if len(paths) != len(set(paths)):
            rows.append({'kind': 'supplement_uniqueness', 'paper': paper['title'],
                         'ok': False, 'failures': ['duplicate_supplement_path']})
        for supp in supps:
            rows.append(check_supplement(paper, supp, base))
        declared = paper.get('si_files_found')
        found = sum(1 for s in supps if (base / s['path']).exists())
        if declared is not None and declared != found:
            rows.append({'kind': 'supplement_count', 'paper': paper['title'],
                         'declared': declared, 'found': found, 'ok': False,
                         'failures': ['supplement_count_mismatch']})
    ok = all(r.get('ok') for r in rows)
    inputs = sorted({r['actual_sha256'] for r in rows if r.get('actual_sha256')})
    return {'ok': ok, 'scope_id': scope.get('scope_id'),
            'object_id': scope.get('object_id'), 'rows': rows,
            'inputs': inputs, 'files_checked': len(rows)}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--scope', type=Path, required=True)
    ap.add_argument('--run-dir', type=Path, required=True)
    ap.add_argument('--out', type=Path, required=True)
    a = ap.parse_args()
    scope = json.loads(a.scope.read_text())
    result = verify(scope, a.run_dir)
    result['scope_sha256'] = sha256(a.scope)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'ok': result['ok'], 'files_checked': result['files_checked'],
                      'inputs': len(result['inputs'])}, ensure_ascii=False))
    raise SystemExit(0 if result['ok'] else 1)


if __name__ == '__main__':
    main()