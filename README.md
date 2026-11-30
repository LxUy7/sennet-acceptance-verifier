# SenNet / HuBMAP acceptance verifiers

This repository holds frozen verifiers used in PathTrove acceptance records.
The paper-line verifier below is independent of the L2 batch verifier added for
the 2026-11-30 L2 storage acceptance.

## L2 batch verifier (2026-11-30)

`verify_l2_batch.py` checks the six SenNet L2 subset products under
`PTS-000023` and the HuBMAP Histology L2 product under `PTS-000006`:

- every registered manifest member exists and hashes to its registered sha256,
  with no missing or extra member;
- the independent `verify_sennet_layers.py` / `verify_hubmap_layers.py` code
  paths re-read the L1 response bytes through each locator and pass with zero
  schema errors (L2-1 disposition, L2-2 value fidelity, L2-7 evidence);
- the frozen `stability_and_mutation_checks.json` evidence shows two byte-stable
  rebuilds, a synthetic next snapshot, and detected raw-value, omission and
  unit-conversion corruptions (L2-3);
- the SenNet L1 API manifest's 3,024 members and the 53 HuBMAP L1 direct
  upstream files match their registered bytes.

It deliberately does **not** cover L2-4 group synonymy, L2-5 definition versus
value, L2-6 blind classification, L2-8 download execution, or any semantic
adjudication.  `formal_acceptance` remains false.

```sh
python3 -m pip install -r requirements.txt
python3 selftest_l2.py --output selftest_l2_results.json
python3 verify_l2_batch.py --case case.json --output result.json
```

`case.json` names the local L1 runs, L2 product directories, registered
manifests and frozen stability evidence.  Exit status is 0 only when every
check passes.

# SenNet R4-7 paper-line verifier

Checks storage identity and attribution of the frozen SenNet R4-7 paper scope
(PTS-000023): three full texts and the two available Nature supplements.  This
verifier does **not** judge scientific content or whether a supplement's claims
are correct.

## What it checks

For every paper in the frozen scope:

- full text exists and its sha256 equals the frozen value;
- file magic matches the extension (PDF, XML, HTML);
- the full text mentions its own DOI or all first four title words;
- every supplement exists and its sha256 equals the frozen value;
- the supplement filename starts with the article token derived from the DOI
  (`10.1038/s41588-025-02314-y` -> `41588_2025_2314`);
- the supplement URL host is exactly `static-content.springer.com` and the DOI
  appears in the URL path;
- PDF supplements start with `%PDF-` and contain the `Reporting Summary` marker;
- XLSX supplements are ZIP files with a `Table S1` sheet and a first cell
  beginning with `Table S1`;
- supplement paths are unique and the declared supplement count matches the
  number of files present.

## Usage

```sh
python3 -m pip install -r requirements.txt
python3 verify_paper_line.py --scope paper_scope.json --run-dir . --out result.json
```

`paper_scope.json` is the frozen scope; every path in it is relative to
`--run-dir`.  Exit status is 0 only when every row passes.

## Self-test

```sh
python3 selftest_run.py
```

Builds synthetic fixtures and checks one clean case plus six mutations:
tampered byte, wrong filename, wrong XLSX sheet, PDF without the Reporting
Summary marker, full-text identity mismatch, and a missing supplement.
`selftest_results.json` records the result (`passed: true` for the frozen
commit).

## Adversarial test

```sh
python3 adversarial_test.py
```

Attempts seven ways to make a wrong or tampered supplement look acceptable:
host suffix spoofing, DOI only in the query string, a `Table S10` sheet,
an embedded (not leading) article token, duplicate paths, same-size XLSX
corruption, and a same-named Reporting Summary from another paper.  The first
six are rejected.  The seventh is accepted as a **documented residual risk**:
a supplement's identity rests on the frozen scope URL plus sha256, and this
case necessarily rewrites that sha256.  The frozen scope's own sha256 is
recorded in the acceptance record.

## Real scope

`real_scope_run.json` is the result of running this verifier on the real frozen
scope: 5 files checked, all rows pass, 5 input sha256 values.  Scope sha256:
`e411bed36b1e49c39fa0321285c528e12a9a56cd6a90414ec31db860033b2784`.