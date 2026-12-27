# Results

Measured on 27 December 2026 on an HP EliteBook 840 G4 (Core i7-7600U, 8 GB RAM, Windows 10, Python 3.11.9). About 1.1 GB of RAM was free at the start. Every number comes from `results/raw`; the complete tables are in [results/tables.md](../results/tables.md).

## A. Cost on clean data

30 batches of about 5,000 rows, 151,061 records.

| | Plain job | Self-healing pipeline |
|---|---|---|
| Mean time per batch | 63.5 ms (sd 12.1) | 336.4 ms (sd 54.2) |
| Throughput | 79,277 records/s | 14,968 records/s |
| False alarms | – | 0 |

Protection makes loading about 5.3 times slower.

## B and C. With and without self-healing

The same 230 faulty files (690,122 original rows) in three modes.

| | No checks | Detection only | Self-healing |
|---|---|---|---|
| Batches loaded | 160 | 39 | 149 |
| Batches with wrong rows in the output | 135 | 24 | 19 |
| Batches leaving partial output | 20 | 0 | 0 |
| Correct rows | 390,787 (56.6%) | 100,018 (14.5%) | 422,415 (61.2%) |
| Correct apart from a marked placeholder | 0 | 0 | 2,477 (0.4%) |
| Wrong rows | 167,041 | 16,920 | 14,735 |
| Original rows not loaded | 180,564 | 574,666 | 251,977 |

![Outcomes](../results/charts/outcomes_by_mode.png)

- Compared with no checks, wrong rows fell by 91%, and slightly more correct rows were loaded.
- Compared with detection only, about four times as many correct rows were delivered with a similar number of wrong rows. This is the actual benefit of recovery.
- The rows not loaded are mostly from batches that were held on purpose.

## C. Detection

| Batch level | |
|---|---|
| Faulty batches detected | 206 of 230 |
| Clean batches with a false alarm | 0 of 230 |
| Accuracy | 94.8% |
| Precision | 100% |
| Recall | 89.6% (95% interval 84.9% to 92.9%) |
| F1 score | 0.945 |
| Mean detection latency, 3,000 rows | 235 ms |

Zero false alarms in 230 batches does not mean a rate of zero. The 95% upper bound is about 1.6%.

![Detection by variant](../results/charts/detection_by_variant.png)

**Detection was all or nothing for almost every variant.** 41 of 46 variants were found every time. All 24 misses come from the other five:

| Variant | Detected | Why it is hard |
|---|---|---|
| 2% more missing optional values | 0 of 5 | Alert needs 3 points above the usual share |
| 10% fewer records | 0 of 5 | Alert needs about 15% |
| 10% more records | 0 of 5 | Same |
| Prices 5% higher | 1 of 5 | Alert needs about 9% in the median |
| 8% of regions overwritten | 0 of 5 | Alert needs a shift of 10 points |

Recall therefore mostly reflects how many subtle variants were included. These 24 batches account for all 14,735 wrong rows in the self-healing run, 12,119 of them from the 5% price change.

## C. Diagnosis

- Every detected batch received exactly the right set of causes (206 of 206), including all compound faults. Over all faulty batches the rate is 89.6%.
- A simple alternative that blames the symptom affecting the most rows was right in 94.8% of the 191 detected single-cause batches; the classifier was right in all 191.

The perfect score should be read with care. The knowledge base and the scenarios have the same author, and the simple alternative is already close.

## C. Recovery

| | |
|---|---|
| Recovered automatically | 125 of 230 (54.3%, 95% interval 47.9% to 60.7%) |
| Recovered, among variants designed to be recoverable | 125 of 130 (96.2%) |
| Held or rejected | 76 |
| Retries used up, rolled back | 5 |
| Undetected | 24 |
| Incidents where recovery was attempted | 145: 140 succeeded, 5 failed |
| Mean, median, 95th percentile recovery time | 235, 191, 537 ms |
| Rows quarantined, duplicates removed | 7,259 and 9,018 |

54.3% is not a shortfall against 100%. 100 of the 230 batches had faults that should not be repaired automatically, such as a missing amount column. The five recoverable batches that were not recovered are the undetected 2% variant. The five failures are the variant that never succeeds, where giving up is correct.

![Recovery time by cause](../results/charts/recovery_time_by_cause.png)

Conversions and renames take longest because the batch is inspected a second time. Recovery times are milliseconds because faults are injected and retries wait only 50 to 200 ms. They are not comparable to incident times in operation.

## C. Integrity of the 125 recovered batches

| | |
|---|---|
| Duplicate keys, missing required values, invalid values | 0, 0, 0 |
| Wrong rows against ground truth | 0 |
| Received = loaded + quarantined + duplicates removed | 125 of 125 |
| Passed all verification checks | 125 of 125 |

The last row is true by design, since a batch that fails verification is never published. The comparison with ground truth is the independent evidence.

## D. Scalability

Mean of three runs, each in its own process.

| Records | Clean, 5,000-row files | One file in five faulty | One large faulty file |
|---|---|---|---|
| 5,000 | 0.47 s, 81 MB | 0.67 s, 82 MB | 0.65 s, 82 MB |
| 10,000 | 0.80 s, 82 MB | 1.11 s, 84 MB | 1.05 s, 89 MB |
| 25,000 | 1.90 s, 83 MB | 2.14 s, 84 MB | 2.50 s, 109 MB |
| 50,000 | 3.92 s, 84 MB | 4.32 s, 85 MB | 4.14 s, 144 MB |
| 100,000 | 7.80 s, 84 MB | 9.90 s, 85 MB | 9.03 s, 207 MB |

![Time](../results/charts/scalability_time.png)
![Memory](../results/charts/scalability_memory.png)

- Time grows roughly linearly. Clean throughput levels off at about 12,900 records per second.
- With many small files memory stays flat. With one large file it grows with the file.
- For one 100,000-row faulty file, detection takes 1.9 s and recovery 6.3 s.

## E. Recovery strategies

Five seeds, 14,995 original rows per line. Configured strategies are in bold.

| Fault | Strategy | Correct | Marked placeholder | Wrong | Not loaded |
|---|---|---|---|---|---|
| 10% duplicates | **Deduplicate** | 14,995 | 0 | 0 | 0 |
| | Hold batch | 0 | 0 | 0 | 14,995 |
| 2% conflicting duplicates | **Quarantine both versions** | 14,695 | 0 | 0 | 300 |
| | Keep first version | 14,839 | 0 | 156 | 0 |
| 15% missing optional values | **Placeholder** | 12,491 | 2,504 | 0 | 0 |
| | Most frequent value | 13,777 | 0 | 1,218 | 0 |
| | Quarantine rows | 12,491 | 0 | 0 | 2,504 |
| 20% category synonyms | **Convert** | 14,995 | 0 | 0 | 0 |
| | Quarantine rows | 11,996 | 0 | 0 | 2,999 |

The attractive shortcuts load wrong data without a warning. Keeping the first version was wrong for 156 of 300 conflicts, which is no better than a coin toss. Filling with the most frequent value was wrong for 1,218 of 2,504 rows.

**Retry limit.** 19 of 30 batches failed on the first attempt, with a failure probability of 0.5 per attempt.

| Maximum retries | Recovered | Mean recovery time |
|---|---|---|
| 0 | 0 of 19 | – |
| 1 | 11 of 19 | 158 ms |
| 2 | 14 of 19 | 169 ms |
| 3 (configured) | 18 of 19 | 266 ms |
| 5 | 19 of 19 | 351 ms |

![Retry limit](../results/charts/retry_limit.png)

With 19 batches these rates are rough. No failed batch left rows in the output.
