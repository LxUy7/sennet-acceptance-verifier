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