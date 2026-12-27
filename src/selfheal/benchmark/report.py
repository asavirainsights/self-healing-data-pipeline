"""Turn raw results into summary.json, Markdown tables and charts."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

from . import metrics as m

BLUE, ORANGE, AQUA = "#257de0", "#f47230", "#00b894"
INK, MUTED, GRID = "#191919", "#666666", "#e6e6e6"
MODES = ["unguarded", "detect_only", "self_healing"]
MODE_LABEL = {"unguarded": "No checks", "detect_only": "Detection only", "self_healing": "Self-healing"}


def summarise(raw: dict[str, pd.DataFrame]) -> dict[str, Any]:
    """Compute every reported number from the stored raw rows."""
    a, bc, inc, d, e, r = (raw[k] for k in ("a", "bc", "incidents", "d", "e_strategies", "e_retries"))
    bc = bc.fillna({"expected_causes": "", "actual_causes": "", "naive_cause": ""})
    by_mode = {mode: bc[bc["mode"] == mode] for mode in MODES}
    healing = by_mode["self_healing"]
    heal_inc = inc[(inc["mode"] == "self_healing") & (inc["variant"] != "clean")]
    # Guard against comparing modes on different inputs.
    inputs = bc.groupby(["seed", "batch_no"])["input_sha256"].nunique()
    if (inputs != 1).any():
        raise ValueError("modes were not run on identical inputs")
    per_variant = (healing[healing["variant"] != "clean"].assign(
        detected=lambda x: x["incidents"] > 0, diagnosed=lambda x: x["expected_causes"] == x["actual_causes"],
        as_expected=lambda x: x["status"] == x["expected_status"])
        .groupby("variant").agg(runs=("variant", "size"), detected=("detected", "sum"), diagnosed=("diagnosed", "sum"),
                                as_expected=("as_expected", "sum"), wrong_rows=("wrong", "sum"),
                                expected_status=("expected_status", "first"),
                                statuses=("status", lambda s: ", ".join(sorted(set(s))))))
    a_mode = {}
    for mode, g in a.groupby("mode"):
        a_mode[mode] = {
            "batches": len(g), "records": int(g["received"].sum()), "mean_ms_per_batch": round(float(g["total_ms"].mean()), 1),
            "std_ms_per_batch": round(float(g["total_ms"].std()), 1),
            "records_per_second": round(float(g["received"].sum() / (g["total_ms"].sum() / 1000)), 0),
            "false_alarms": int((g["incidents"] > 0).sum())}
    scale = d.groupby(["layout", "faulty", "size"]).agg(
        runs=("seconds", "size"), seconds=("seconds", "mean"), seconds_std=("seconds", "std"),
        records_per_second=("records_per_second", "mean"), detection_ms=("detection_ms_per_batch", "mean"),
        recovery_ms=("recovery_ms_per_faulty_batch", "mean"), peak_memory_mb=("peak_memory_mb", "max")).round(2).reset_index()
    strategies = e.groupby(["variant", "strategy"], sort=False).agg(
        runs=("seed", "size"), truth_rows=("truth_rows", "sum"), correct=("correct", "sum"), placeholder=("placeholder", "sum"),
        wrong=("wrong", "sum"), missing=("missing", "sum"), recovery_ms=("recovery_ms", "mean"),
        statuses=("status", lambda s: ", ".join(sorted(set(s))))).round(1).reset_index()
    failed_first = r[r["first_attempt_failed"] == 1]
    retry = failed_first.assign(
        ok=failed_first["status"] == "RECOVERED",
        recovery_ms=failed_first["recovery_ms"].where(failed_first["status"] == "RECOVERED")).groupby("retry_limit").agg(
        faulty_batches=("ok", "size"), recovered=("ok", "sum"), rate=("ok", "mean"),
        mean_recovery_ms=("recovery_ms", "mean"), wrong_rows=("wrong", "sum")).round(4).reset_index()
    ok = heal_inc[heal_inc["status"] == "RECOVERED"]
    by_cause = ok.groupby("root_cause").agg(incidents=("recovery_ms", "size"), mean_ms=("recovery_ms", "mean"),
                                            median_ms=("recovery_ms", "median")).round(1).reset_index()

    def records(frame: pd.DataFrame) -> list[dict[str, Any]]:
        return json.loads(frame.to_json(orient="records"))

    return {
        "a_clean_performance": a_mode,
        "detection": m.detection_metrics(healing),
        "outcomes_by_mode": {mode: m.outcome_metrics(by_mode[mode]) for mode in MODES},
        "recovery": m.recovery_metrics(healing, heal_inc),
        "integrity": m.integrity_metrics(healing),
        "per_variant": records(per_variant.reset_index()),
        "recovery_time_by_cause": records(by_cause),
        "scalability": records(scale), "strategies": records(strategies), "retry_limits": records(retry),
        "scenario_count": int(healing.loc[healing["variant"] != "clean", "scenario"].nunique()),
        "variant_count": int(len(per_variant)),
        "largest_run_records": int(d["size"].max()),
    }


def markdown_table(frame: pd.DataFrame) -> str:
    def cell(value: Any) -> str:
        if value is None or (isinstance(value, float) and pd.isna(value)):
            return "–"
        return f"{value:,.3f}".rstrip("0").rstrip(".") if isinstance(value, float) else (
            f"{value:,}" if isinstance(value, int) and not isinstance(value, bool) else str(value).replace("|", ", "))

    lines = ["| " + " | ".join(frame.columns) + " |", "|" + "---|" * len(frame.columns)]
    lines += ["| " + " | ".join(cell(v) for v in row) + " |" for row in frame.astype(object).itertuples(index=False)]
    return "\n".join(lines)


def write_tables(summary: dict[str, Any], path: Path) -> None:
    def pairs(data: dict[str, Any]) -> str:
        return markdown_table(pd.DataFrame({"metric": list(data), "value": [str(v) if isinstance(v, list) else v for v in data.values()]}))

    parts = [
        "# Result tables\n\nGenerated by `selfheal benchmark` from the files in `results/raw`. Do not edit.",
        "## A. Clean data\n\n" + markdown_table(pd.DataFrame(summary["a_clean_performance"]).T.reset_index(names="mode")),
        "## B and C. Outcomes for injected batches\n\n" + markdown_table(pd.DataFrame(summary["outcomes_by_mode"]).reset_index(names="metric")),
        "## C. Detection and diagnosis\n\n" + pairs(summary["detection"]),
        "## C. Recovery\n\n" + pairs(summary["recovery"]),
        "## C. Data integrity\n\n" + pairs(summary["integrity"]),
        "## C. Results by variant\n\n" + markdown_table(pd.DataFrame(summary["per_variant"])),
        "## C. Recovery time by cause\n\n" + markdown_table(pd.DataFrame(summary["recovery_time_by_cause"])),
        "## D. Scalability\n\n" + markdown_table(pd.DataFrame(summary["scalability"])),
        "## E. Strategy comparison\n\n" + markdown_table(pd.DataFrame(summary["strategies"])),
        "## E. Retry limit\n\n" + markdown_table(pd.DataFrame(summary["retry_limits"])),
    ]
    path.write_text("\n\n".join(parts) + "\n", encoding="utf-8")


def _axes(title: str, width: float = 7.2, height: float = 4.0) -> tuple[plt.Figure, plt.Axes]:
    fig, ax = plt.subplots(figsize=(width, height), dpi=150)
    ax.set_title(title, loc="left", fontsize=11, color=INK, pad=12)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(GRID)
    ax.tick_params(colors=MUTED, length=0, labelsize=9)
    ax.set_axisbelow(True)
    return fig, ax


def _save(fig: plt.Figure, path: Path) -> None:
    fig.tight_layout()
    fig.savefig(path, facecolor="white")
    plt.close(fig)


def write_charts(summary: dict[str, Any], folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    outcomes = summary["outcomes_by_mode"]

    fig, ax = _axes("Rows from faulty batches, compared with the clean original")
    labels = [MODE_LABEL[x] for x in MODES]
    groups = [("Correct", BLUE, lambda o: o["rows_correct"] + o["rows_placeholder"]), ("Wrong, loaded", ORANGE, lambda o: o["rows_wrong"]),
              ("Not loaded", AQUA, lambda o: o["rows_missing"])]
    for i, (name, colour, pick) in enumerate(groups):
        share = [100 * pick(outcomes[x]) / outcomes[x]["rows_expected"] for x in MODES]
        bars = ax.bar([p + (i - 1) * 0.27 for p in range(3)], share, width=0.25, color=colour, label=name)
        ax.bar_label(bars, fmt="%.1f%%", fontsize=8, color=INK, padding=2)
    ax.set_xticks(range(3), labels)
    ax.set_ylabel("% of original rows", color=MUTED, fontsize=9)
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.legend(frameon=False, fontsize=9, ncols=3, loc="upper left", bbox_to_anchor=(0, -0.1))
    _save(fig, folder / "outcomes_by_mode.png")

    variants = pd.DataFrame(summary["per_variant"])
    variants["rate"] = 100 * variants["detected"] / variants["runs"]
    fig, ax = _axes("Detection rate by scenario variant", height=9.2)
    order = variants.iloc[::-1]
    ax.barh(order["variant"], order["rate"], color=BLUE, height=0.6)
    for y, (rate, hit, runs) in enumerate(zip(order["rate"], order["detected"], order["runs"])):
        ax.text(rate + 1, y, f"{hit}/{runs}", va="center", fontsize=7.5, color=INK)
    ax.set_xlim(0, 110)
    ax.set_ylim(-0.7, len(order) - 0.3)
    ax.tick_params(axis="y", labelsize=7.5)
    ax.set_xlabel("% of runs detected", color=MUTED, fontsize=9)
    _save(fig, folder / "detection_by_variant.png")

    causes = pd.DataFrame(summary["recovery_time_by_cause"]).sort_values("mean_ms")
    fig, ax = _axes("Mean recovery time by root cause", height=4.4)
    bars = ax.barh(causes["root_cause"].str.replace("_", " "), causes["mean_ms"], color=BLUE, height=0.6)
    ax.bar_label(bars, fmt="%.0f ms", fontsize=8, color=INK, padding=3)
    ax.set_xlim(0, causes["mean_ms"].max() * 1.15)
    ax.set_xlabel("ms from detection to verified output", color=MUTED, fontsize=9)
    _save(fig, folder / "recovery_time_by_cause.png")

    scale = pd.DataFrame(summary["scalability"])
    series = [("batched", False, BLUE, "Clean, 5,000-row files"), ("batched", True, ORANGE, "Faults, 5,000-row files"),
              ("single_file", True, AQUA, "Faults, one large file")]
    for column, title, unit, name in [
        ("seconds", "Processing time by dataset size", "seconds", "scalability_time"),
        ("records_per_second", "Throughput by dataset size", "records per second", "scalability_throughput"),
        ("peak_memory_mb", "Peak process memory by dataset size", "MB", "scalability_memory"),
    ]:
        fig, ax = _axes(title)
        for layout, faulty, colour, label in series:
            g = scale[(scale["layout"] == layout) & (scale["faulty"] == faulty)].sort_values("size")
            ax.plot(g["size"] / 1000, g[column], color=colour, linewidth=2, marker="o", markersize=6, label=label)
        ax.set_ylim(bottom=0)
        ax.set_xlabel("thousand records", color=MUTED, fontsize=9)
        ax.set_ylabel(unit, color=MUTED, fontsize=9)
        ax.grid(axis="y", color=GRID, linewidth=0.8)
        ax.legend(frameon=False, fontsize=9)
        _save(fig, folder / f"{name}.png")

    retry = pd.DataFrame(summary["retry_limits"])
    fig, ax = _axes("Batches recovered from random load failures, by retry limit", height=3.6)
    bars = ax.bar(retry["retry_limit"].astype(str), 100 * retry["rate"], color=BLUE, width=0.55)
    ax.bar_label(bars, labels=[f"{a}/{b}" for a, b in zip(retry["recovered"], retry["faulty_batches"])], fontsize=9, color=INK, padding=2)
    ax.set_ylim(0, 112)
    ax.set_xlabel("maximum retries", color=MUTED, fontsize=9)
    ax.set_ylabel("% recovered", color=MUTED, fontsize=9)
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    _save(fig, folder / "retry_limit.png")
