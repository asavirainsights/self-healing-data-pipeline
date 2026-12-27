# Limitations

## Evidence

- **Synthetic data and self-written faults.** The same author wrote the injectors, the detectors and the expectations. Results show that the system does what it was designed to do. They do not predict performance on real incidents.
- **Results depend on the fault mix.** Recall and recovery rate would change with other variants or severities.
- **Repeated seeds are not independent evidence.** For deterministic faults, such as a missing column, five seeds give the same answer five times. The reported confidence intervals treat runs as independent and are therefore too narrow.
- **One laptop.** Timings were measured on a machine in normal use, with few repeats.
- **The unguarded job is a low bar.** Detection only is the fairer comparison.

## Detection

- Small changes pass unnoticed: volume changes of roughly 15% or less, price-level changes below about 9%, category shifts below 10 percentage points, and small increases in missing optional values. Lower thresholds would catch more and raise more false alarms.
- Values that are wrong but plausible cannot be found. An amount of 50 instead of 40 breaks no rule.
- Statistical checks need five accepted batches of similar size. Before that, only rules and schema checks apply.
- There is no seasonality model. A weekly pattern in volume would raise alarms.
- An undetected faulty batch enters the baseline and can slowly shift it.

## Diagnosis

- The evidence score is a weighted share of matching signals, not a calibrated probability.
- Causes outside the knowledge base are reported as `unclassified` and held.
- The system names the kind of fault. It cannot say which upstream system or change caused it.

## Recovery

- Lost data cannot be restored. Truncated or missing rows need a new delivery.
- Quarantined rows are kept and can be inspected, but there is no tool to correct and resubmit individual rows. Corrected rows must arrive in a new file.
- A placeholder makes missing data explicit. It does not recover the value.
- Conflicting duplicates remove both versions from the output, so correct rows are withheld too.

## Engineering

- One process and one writer. SQLite does not suit several pipelines writing at once.
- One contract at a time. A changed contract needs a new workspace.
- A file is read into memory completely, so file size is limited (200 MB by default). Experiments go up to 100,000 records.
- CSV records must not contain line breaks. This is what allows damage to be isolated to single lines.
- Files are submitted by command or dashboard. There is no scheduler or folder watcher.
- Storage faults are simulated as a locked database. Disk-full and power-loss conditions were not tested. Recovery after a killed process is tested.
- The dashboard has no login. It listens on the local machine only.
