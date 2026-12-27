# Recovery strategies

Policies are in `config/recovery_policies.yaml`. The strategy for a cause can be changed there without touching code.

## Three classes of failure

| Class | Meaning | Causes |
|---|---|---|
| Automatic | Safe without domain knowledge | Exact duplicates, unexpected column, missing optional column, rows with invalid or missing required values, corrupt rows, conflicting duplicates, temporary processing or storage faults |
| Configurable | Safe only because the configuration says how | Renamed column with an approved alias, convertible formats, known category synonyms, placeholder for optional values |
| Manual | Never repaired automatically | Missing required column, abnormal volume, shifted distributions, unreadable file, code defects |

## What each strategy does

| Strategy | Action | Safety condition |
|---|---|---|
| `deduplicate` | Removes exact copies, keeps the first | At most 60% of rows affected |
| `quarantine_records` | Sets invalid rows aside with their original content | At most 20% of rows (10% for conflicts) |
| `normalise_values` | Converts values with exactly one lossless reading, quarantines the rest | At most 20% quarantined |
| `impute_placeholder` | Fills optional nulls with an explicit placeholder | At most 50% of rows; required columns are refused when the contract loads |
| `rename_column` | Maps an approved alias to the contract name | Alias listed in the contract and evidence score at least 0.8 |
| `ignore_extra_column` | Leaves unknown columns out of the output | None needed; values stay in the raw file |
| `add_null_column` | Loads an absent optional column as null | Column is optional |
| `rollback_and_retry` | Removes partial output, waits, tries again | At most 3 retries with exponential backoff |
| `rollback_only` | Removes partial output and stops | For defects, where a retry cannot help |
| `hold_batch` | Loads nothing and waits for a person | Used whenever a condition above fails |
| `reject_input` | Records the file as unusable | – |

A limit of 30% also applies to all quarantined rows of a batch together.

`keep_first_version` and `impute_mode` exist only for Experiment E. They look more complete but load wrong values.

## Guarantees

- Raw files are copied before parsing and never changed. Verification compares their hash.
- Every changed cell is stored with its old and new value.
- Every removed row is stored with its original content and the reason.
- A retried or repeated batch does not produce duplicate output.
- Nothing is published until all checks pass.
- Dates such as `03/04/2026` are not guessed. Their format is ambiguous, so they are not converted.

## Releasing a held batch

An unusual volume or distribution may be genuine. After checking with the producer, an operator can load the batch:

```powershell
.\selfheal.cmd release B-0123456789ab
```

This waives only the statistical objection. All other checks still apply, and a batch held for unusable data cannot be released.
