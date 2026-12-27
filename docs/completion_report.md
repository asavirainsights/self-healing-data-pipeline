# Project completion report

27 December 2026

## 1. Implemented

All ten phases are complete.

| Phase | Result |
|---|---|
| 1. Environment, architecture | Windows 10, Python 3.11.9, 8 GB RAM (about 1 GB free), 240 GB disk free. SQLite and pandas chosen. |
| 2. Core pipeline | CSV, JSON and JSON Lines ingestion, raw copy, batch ids, staged loading |
| 3. Detection | Validation rules, schema drift, statistical checks, root-cause classifier |
| 4. Recovery | 9 data repair strategies (7 configured, 2 for comparison), retries, quarantine, rollback, hold and release, 11 checks |
| 5. Failure injection | 19 scenarios, 46 variants, expected and actual results stored |
| 6. Tests | 232 tests |
| 7. Benchmark | Experiments A to E, raw CSV files, tables, 7 charts |
| 8. Dashboard | 7 pages on live data |
| 9. Documentation | README and 8 documents |
| 10. Final verification | Described below |

## 2. Tested

- 232 automated tests: 232 passed, 0 failed, 0 skipped.
- The demo ran through `demo.cmd`; every scene ended as expected.
- All dashboard pages were opened in a browser, and a simulation was run from the page.
- A fresh clone was installed with `setup.cmd`; its demo and all 232 tests passed there too.
- The published summary is recomputed from the raw rows by a test.

Problems found by testing and fixed: missing values hidden inside a renamed column, valid rows quarantined with invalid duplicates, synonyms mistaken for a category shift, and a `pyarrow` version incompatible with NumPy 1.26.

## 3. Main results

See [results.md](results.md). In short: 206 of 230 faults detected, no false alarms in 230 clean batches, 125 batches recovered with no wrong rows, 235 ms mean recovery time, 100,000 records in 7.8 s.

## 4. Location

`C:\Users\hp\self-healing-data-pipeline`, a local git repository. Nothing has been pushed.

## 5. Commands

```powershell
.\selfheal.cmd dashboard
```

```powershell
.\demo.cmd
```

## 6. Remaining limitations

Synthetic data and self-written faults, small shifts missed, plausible wrong values undetectable, single writer. No scheduler. Installation was tested from a fresh clone on this laptop, not on another computer. Full list: [limitations.md](limitations.md).

## 7. Strongest verified numbers

1. 206 of 230 injected faults detected (89.6%), with 0 false alarms in 230 clean batches.
2. 125 of 130 recoverable faulty batches recovered (96.2%), with 0 wrong rows against ground truth and a mean recovery time of 235 ms.
3. 91% fewer wrong rows loaded than by an unchecked job (14,735 against 167,041).
