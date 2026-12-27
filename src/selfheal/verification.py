"""Independent verification of staged output.

The checks are written in SQL against what was really stored and re-read the
raw file. They share the contract with the detectors but none of their code, so
a bug in a detector or a repair does not automatically hide itself here.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .config import Contract
from .database import Database
from .models import Batch, CheckResult


def recount_raw_records(path: Path) -> int:
    """Count the records in the raw file without the ingestion parser."""
    data = path.read_bytes().removeprefix(b"\xef\xbb\xbf").rstrip()
    if not data:
        return 0
    if path.suffix.lower() == ".csv":
        return data.count(b"\n")   # the header takes the first line
    if data.lstrip().startswith(b"["):
        return len(json.loads(data))
    return data.lstrip().count(b"\n") + 1


class Verifier:
    def __init__(self, db: Database) -> None:
        self.db = db
        self.contract: Contract = db.contract

    def verify(self, batch: Batch, expected_rows: int) -> list[CheckResult]:
        """Check the staged rows, the set-aside rows and the raw file."""
        bid = (batch.batch_id,)
        one = self.db.scalar
        pk = f'"{self.contract.primary_key}"'
        checks: list[CheckResult] = []

        def check(name: str, actual: object, expected: object = 0) -> None:
            checks.append(CheckResult(name, actual == expected, expected, actual))

        staged = one("SELECT COUNT(*) FROM records_staging WHERE batch_id=?", bid)
        aside = one("SELECT COUNT(*) FROM quarantine_records WHERE batch_id=?", bid)
        raw = Path(batch.raw_path)
        check("staged_row_count", staged, expected_rows)
        check("reconciliation_input_equals_loaded_plus_set_aside", staged + aside, recount_raw_records(raw))
        check("raw_file_unchanged", hashlib.sha256(raw.read_bytes()).hexdigest(), batch.sha256)
        check("source_rows_accounted_once", one(
            """SELECT COUNT(*) FROM (SELECT source_row FROM (
                 SELECT source_row FROM records_staging WHERE batch_id=?
                 UNION ALL SELECT row_number FROM quarantine_records WHERE batch_id=?)
               GROUP BY source_row HAVING COUNT(*)>1)""", bid * 2))
        check("duplicate_keys", one(
            f"SELECT COUNT(*) FROM (SELECT 1 FROM records_staging WHERE batch_id=? GROUP BY {pk} HAVING COUNT(*)>1)", bid))
        check("keys_already_loaded_by_other_batches", one(
            f"""SELECT COUNT(*) FROM records_staging s JOIN records_processed p ON p.{pk}=s.{pk}
                WHERE s.batch_id=? AND p.batch_id<>s.batch_id""", bid))
        stored = [r["name"] for r in self.db.rows("PRAGMA table_info(records_staging)")]
        check("output_schema", stored, [*self.contract.column_names, "batch_id", "source_row"])

        null_terms, type_terms, value_terms = [], [], []
        params: list[object] = []
        for name, spec in self.contract.columns.items():
            col = f'"{name}"'
            if spec.required:
                null_terms.append(f"{col} IS NULL")
            kinds = {"integer": "'integer'", "float": "'real'"}.get(spec.type, "'text'")
            type_terms.append(f"({col} IS NOT NULL AND typeof({col})<>{kinds})")
            if spec.type == "date":
                type_terms.append(f"({col} IS NOT NULL AND date({col}) IS NOT {col})")
            for bound, op in ((spec.min, "<"), (spec.max, ">")):
                if bound is not None:
                    value_terms.append(f"{col} {op} ?")
                    params.append(bound)
            if spec.allowed:
                value_terms.append(f"({col} IS NOT NULL AND {col} NOT IN ({', '.join('?' * len(spec.allowed))}))")
                params.extend(spec.allowed)

        def violations(terms: list[str], values: list[object] | None = None) -> int:
            return one(f"SELECT COUNT(*) FROM records_staging WHERE batch_id=? AND ({' OR '.join(terms)})",
                       [batch.batch_id, *(values or [])])

        check("missing_required_values", violations(null_terms))
        check("invalid_types_or_dates", violations(type_terms))
        check("values_outside_contract", violations(value_terms, params))
        return checks

    def verify_published(self, batch_id: str, expected: int) -> CheckResult:
        actual = self.db.scalar("SELECT COUNT(*) FROM records_processed WHERE batch_id=?", (batch_id,))
        return CheckResult("published_row_count", actual == expected, expected, actual)
