# Contributing

Bug reports and suggestions are welcome as GitHub issues. Please include the command you ran, the output, and your Python version.

## Set up

```powershell
.\setup.cmd
.\.venv\Scripts\python.exe -m pytest
```

## Common changes

| To | Edit |
|---|---|
| Add a validation rule | `src/selfheal/validation.py`, then use it in `config/contract.yaml` |
| Add a root cause | `config/root_causes.yaml` and `config/recovery_policies.yaml` |
| Add a recovery strategy | `src/selfheal/recovery/strategies.py` |
| Add a fault scenario | `src/selfheal/injection.py` and `config/scenarios.yaml` |

## Ground rules

- Raw input files are never changed or deleted.
- A repair must be recorded, and must pass verification before anything is published.
- Published figures come from a benchmark run. If a change affects them, run the benchmark again and update [docs/results.md](docs/results.md); do not edit numbers by hand.
- New behaviour needs a test, including the case where recovery should fail.
