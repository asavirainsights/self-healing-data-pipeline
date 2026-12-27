# Demo guide

About five minutes. Run the demo once before recording, so the environment is ready.

## Command line (2 minutes)

```powershell
.\demo.cmd --pause
```

It waits for Enter after each scene.

| Scene | Show | Say |
|---|---|---|
| 1. Clean data | All batches `COMPLETED` | "Accepted batches form the baseline for the statistical checks." |
| 2. Two faults in one file | Two diagnoses, then the sum: received = loaded + quarantined + duplicates | "Every row is accounted for. Nothing disappears." |
| 3. Renamed column | Five symptoms, one diagnosis | "The missing values are a side effect. The rename is the cause." |
| 4. Job dies half-way | "2000 partial rows removed", then success on attempt 2 | "Partial output is removed before the retry, so there are no duplicates." |
| 5. Missing amount column | `HELD`, nothing loaded | "The system knows when not to repair." |
| 6. Audit trail | Row counts | "Every decision is stored." |

The demo can be repeated. Each run creates new batches in the same history.

## Dashboard (3 minutes)

```powershell
.\selfheal.cmd dashboard
```

1. **Overview:** health says "Needs review", because the batch from scene 5 is waiting for a person.
2. **Incidents:** select the renamed column. Show the evidence and the recovery attempt.
3. **Failure simulation:** choose "S19 Two faults at once" and run it. Walk through detection, diagnosis, verification and the comparison with expectations.
4. **Failure simulation:** choose "S08 Sudden volume decrease", variant "minus 10pct". It is usually missed. Say so: small changes are below the threshold.
5. **Experiment results:** show the comparison with and without self-healing.

## Likely questions

**Why not recover everything?** A missing amount cannot be reconstructed. Guessing would replace a visible problem with an invisible one.

**Is there machine learning?** No. There is no labelled incident history, and rules can be explained and checked.

**Is the evidence score a probability?** No. It is the weighted share of expected signals that were present.

**Why is precision 100%?** The clean data is synthetic and well behaved, and thresholds are conservative. The price is that small shifts are missed.

**How would this grow?** Replace SQLite with a server database or a table format with transactions, and run the same steps under an orchestrator.

## Starting over

To begin with an empty history, close the dashboard and rename or delete `runtime\main`. This removes the demo history, but not the benchmark results.
