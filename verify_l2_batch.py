#!/usr/bin/env python3
"""Verify the SenNet and HuBMAP L2 products that are registered in the KB.

Scope of this verifier (stated so the acceptance record cannot silently widen it):

* manifest integrity: every registered member exists locally and hashes to the
  registered sha256; no extra or missing member;
* L2-1 file disposition: the independent layer verifiers re-derive every L1
  record and require a disposition row for each;
* L2-2 value fidelity / L2-7 evidence: the independent layer verifiers re-read
  the L1 response bytes through each stored locator and compare raw records,
  facet entries, selected values, units and file checksums; they do not import
  the builder;
* L2-3 stability: the frozen rebuild/mutation evidence must show byte-stable
  rebuilds and detected corruptions;
* L1 upstream availability: the SenNet L1 API manifest members and the 53
  HuBMAP L1 files named as direct upstreams must match their registered bytes.

Not covered and deliberately not claimed: L2-4 group synonymy, L2-5
definition-versus-value adjudication, L2-6 blind classification, L2-8 download
execution, and every semantic judgment.  `formal_acceptance` is always false.
"""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent


def sha256(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def load(path):
    return json.loads(Path(path).read_bytes())


def check_manifest(product_dir, manifest_path):
    manifest = load(manifest_path)
    files = manifest.get('files') or {}
    actual = {p.name: sha256(p) for p in Path(product_dir).iterdir() if p.is_file()}
    missing = sorted(set(files) - set(actual))
    extra = sorted(set(actual) - set(files))
    changed = sorted(name for name in set(files) & set(actual) if files[name] != actual[name])
    return {
        'manifest': str(manifest_path),
        'product_dir': str(product_dir),
        'registered_members': len(files),
        'local_members': len(actual),
        'missing': missing,
        'extra': extra,
        'changed': changed,
        'ok': not missing and not extra and not changed,
    }


def check_sennet_l1(manifest_path, l1_root):
    manifest = load(manifest_path)
    files = manifest.get('files') or {}
    missing, changed = [], []
    for relative, expected in files.items():
        path = Path(l1_root) / relative
        if not path.is_file():
            missing.append(relative)
        elif sha256(path) != expected:
            changed.append(relative)
    return {
        'manifest': str(manifest_path),
        'l1_root': str(l1_root),
        'members': len(files),
        'missing': missing,
        'changed': changed,
        'ok': bool(files) and not missing and not changed,
    }


def check_hubmap_upstream(entries):
    rows = []
    for entry in entries:
        path = Path(entry['path'])
        exists = path.is_file()
        actual = sha256(path) if exists else None
        row = {
            'name': entry['name'],
            'expected_sha256': entry['sha'],
            'path': str(path),
            'exists': exists,
            'actual_sha256': actual,
            'ok': exists and actual == entry['sha'],
        }
        if entry['name'].endswith('.json') and exists:
            try:
                payload = load(path)
                row['json_ok'] = isinstance(payload, dict) and 'hits' in payload
            except Exception as exc:  # noqa: BLE001 - report exact parse failure
                row['json_ok'] = False
                row['json_error'] = type(exc).__name__
            row['ok'] = row['ok'] and row['json_ok']
        rows.append(row)
    return {
        'entries': rows,
        'count': len(rows),
        'ok': bool(rows) and all(row['ok'] for row in rows),
    }


def check_stability(paths):
    rows = []
    for label, path in paths.items():
        data = load(path)
        checks = data.get('checks') or []
        by_name = {check.get('check'): check for check in checks}
        rebuilds = [by_name.get('rebuild-1', {}).get('status'),
                    by_name.get('rebuild-2', {}).get('status')]
        corruptions = [by_name.get(name, {}).get('status') for name in
                       ('raw_value_corruption', 'silent_record_omission', 'unit_conversion_corruption')]
        ok = (data.get('status') == 'passed'
              and all(status == 'passed' for status in rebuilds)
              and all(status == 'detected' for status in corruptions)
              and data.get('original_proposal_unchanged') is True)
        rows.append({'label': label, 'path': str(path), 'status': data.get('status'),
                     'rebuilds': rebuilds, 'corruption_checks': corruptions,
                     'original_proposal_unchanged': data.get('original_proposal_unchanged'),
                     'ok': ok})
    return {'entries': rows, 'ok': bool(rows) and all(row['ok'] for row in rows)}


def run_verifier(command, output_path):
    completed = subprocess.run(command, capture_output=True, text=True, cwd=str(HERE))
    result = {'command': command, 'returncode': completed.returncode,
              'stdout_tail': completed.stdout[-2000:], 'stderr_tail': completed.stderr[-2000:]}
    if completed.returncode != 0:
        result['ok'] = False
        return result
    try:
        report = load(output_path)
    except Exception as exc:  # noqa: BLE001
        result['ok'] = False
        result['error'] = type(exc).__name__
        return result
    result['report'] = report
    result['ok'] = (report.get('mechanical_verification') == 'passed'
                    and report.get('schema_errors') == 0)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--case', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    case = load(args.case)

    with tempfile.TemporaryDirectory(prefix='l2-verify-') as tmp:
        tmp = Path(tmp)
        sennet = case['sennet']
        hubmap = case['hubmap']
        results = {
            'schema': 'ptkb/l2-batch-verification/1',
            'objects': [sennet['object_id'], hubmap['object_id']],
            'sennet': {'subsets': {}, 'l1': check_sennet_l1(sennet['l1_manifest'], sennet['l1_root']),
                       'stability': None, 'verifier_runs': {}},
            'hubmap': {'manifest': check_manifest(hubmap['product_dir'], hubmap['manifest']),
                       'upstream': check_hubmap_upstream(hubmap['upstream']),
                       'stability': None, 'verifier_run': None},
            'scope': {
                'covered': ['L2-1 file disposition', 'L2-2 value fidelity',
                            'L2-3 build stability', 'L2-7 evidence against L1 original'],
                'not_covered': ['L2-4 group synonymy', 'L2-5 definition versus value',
                                'L2-6 blind classification', 'L2-8 download execution',
                                'all semantic adjudication'],
            },
            'formal_acceptance': False,
        }

        stability_paths = {}
        for subset, spec in sennet['subsets'].items():
            report_path = tmp / ('sn-' + subset + '.json')
            command = [sys.executable, str(HERE / 'verify_sennet_layers.py'),
                       '--run', sennet['l1_root'], '--proposal', sennet['proposal_root'],
                       '--subset', subset, '--output', str(report_path)]
            run = run_verifier(command, report_path)
            results['sennet']['verifier_runs'][subset] = run
            results['sennet']['subsets'][subset] = check_manifest(spec['product_dir'], spec['manifest'])
            stability_paths['sennet:' + subset] = spec['stability']
        results['sennet']['stability'] = check_stability(stability_paths)

        hub_report_path = tmp / 'hubmap.json'
        hub_command = [sys.executable, str(HERE / 'verify_hubmap_layers.py'),
                       '--run', hubmap['l1_root'], '--proposal', hubmap['proposal_root'],
                       '--output', str(hub_report_path)]
        results['hubmap']['verifier_run'] = run_verifier(hub_command, hub_report_path)
        results['hubmap']['stability'] = check_stability({'hubmap': hubmap['stability']})

        checks = [
            results['sennet']['l1']['ok'],
            all(row['ok'] for row in results['sennet']['subsets'].values()),
            results['sennet']['stability']['ok'],
            all(run['ok'] for run in results['sennet']['verifier_runs'].values()),
            results['hubmap']['manifest']['ok'],
            results['hubmap']['upstream']['ok'],
            results['hubmap']['stability']['ok'],
            results['hubmap']['verifier_run']['ok'],
        ]
        results['ok'] = all(checks)
        results['checks_passed'] = sum(checks)
        results['checks_total'] = len(checks)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(results, ensure_ascii=False, indent=2, sort_keys=True) + '\n'
        # The temporary directory name is random; canonicalize it so repeated runs
        # of the same inputs produce byte-identical output (验-19 determinism check).
        payload = payload.replace(str(tmp), '${TMPDIR}')
        args.output.write_text(payload)
        print(json.dumps({'ok': results['ok'], 'checks': f'{results["checks_passed"]}/{results["checks_total"]}'}))
        return 0 if results['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())