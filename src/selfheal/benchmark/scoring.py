"""Compare loaded rows with the clean ground truth.

This is the only judge of data correctness in the evaluation. It uses the batch
as it was before injection, which the pipeline never sees.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from ..config import Contract
from ..database import Database


@dataclass
class TruthScore:
    truth_rows: int
    output_rows: int
    correct: int        # present once with every value equal to the truth
    placeholder: int    # correct except for an optional value marked with the placeholder
    wrong: int          # altered values, surplus copies and rows that never existed
    missing: int        # truth rows that are not in the output


def score_batch(db: Database, batch_id: str, truth: pd.DataFrame) -> TruthScore:
    contract: Contract = db.contract
    pk = contract.primary_key
    columns = ", ".join(f'"{c}"' for c in contract.column_names)
    output = db.frame(f"SELECT {columns} FROM records_processed WHERE batch_id=?", (batch_id,))
    expected = truth.set_index(pk)
    if output.empty:
        return TruthScore(len(truth), 0, 0, 0, 0, len(truth))
    known = output[pk].isin(expected.index).to_numpy()
    aligned = expected.reindex(output[pk])
    equal, placeholder = known.copy(), np.zeros(len(output), dtype=bool)
    for name, spec in contract.columns.items():
        if name == pk:
            continue
        got, want = output[name], aligned[name].reset_index(drop=True)
        both_null = (got.isna() & want.isna()).to_numpy()
        if spec.type in ("integer", "float"):
            same = np.isclose(pd.to_numeric(got, errors="coerce").to_numpy(float), want.to_numpy(float))
        else:
            same = (got == want).to_numpy(bool)
        same |= both_null
        if spec.impute is not None:
            marked = (got == spec.impute).to_numpy(bool) & ~same
            placeholder |= marked
            same |= marked
        equal &= same
    first = ~output.assign(ok=equal).loc[equal, pk].duplicated()
    good = np.zeros(len(output), dtype=bool)
    good[np.flatnonzero(equal)] = first.to_numpy()
    return TruthScore(
        truth_rows=len(truth), output_rows=len(output), correct=int((good & ~placeholder).sum()),
        placeholder=int((good & placeholder).sum()), wrong=int((~good).sum()),
        missing=int((~expected.index.isin(output[pk])).sum()))
