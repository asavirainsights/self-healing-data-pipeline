"""Dashboard pages. Each function renders one page."""

from __future__ import annotations

import json
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

from ..config import DEFAULT_WORKSPACE
from ..injection import load_scenarios
from ..pipeline import Pipeline
from ..simulation import next_batch_number, run_simulation, warm_up
from . import data, ui


def _require_batches() -> pd.DataFrame:
    frame = data.batches()
    if frame.empty:
        st.info("No batches have been processed yet. Open **Failure simulation** to run one, or run the demo from the command line.")
        st.stop()
    return frame


def overview() -> None:
    st.title("Pipeline overview")
    batches, incidents = _require_batches(), data.incidents()
    state, note = data.health(batches)
    recovered = int((incidents["status"] == "RECOVERED").sum())
    failed = int((incidents["status"] == "FAILED").sum())
    contained = int((incidents["status"] == "CONTAINED").sum())
    mttr = batches.loc[batches["status"] == "RECOVERED", "recovery_ms"].mean()
    ui.banner(state, note)
    ui.tiles([
        ("Batches processed", f"{len(batches):,}", f"{int((batches['status'] == 'COMPLETED').sum())} needed no recovery"),
        ("Records ingested", f"{int(batches['received'].sum()):,}", f"{int(batches['loaded'].sum()):,} loaded"),
        ("Incidents detected", f"{len(incidents):,}", f"in {incidents['batch_id'].nunique()} batches"),
        ("Recovered incidents", f"{recovered:,}", "verified before loading"),
        ("Failed recoveries", f"{failed:,}", "output rolled back"),
        ("Contained incidents", f"{contained:,}", "batch kept out of the output"),
        ("Automatic recovery rate", ui.percent(recovered / len(incidents) if len(incidents) else None), "recovered / all incidents"),
        ("Average recovery time", ui.milliseconds(mttr), "detection to verified output"),
    ])
    with ui.card("Batch activity", "Where the received rows of the last 40 batches went"):
        ui.activity(batches.tail(40))
    left, right = st.columns(2)
    with left, ui.card("Batches by outcome"):
        counts = batches["status"].map(ui.status).value_counts().rename_axis("outcome").reset_index(name="batches")
        ui.bars(counts, "outcome", "batches", "batches")
    with right, ui.card("Incidents by root cause"):
        if incidents.empty:
            st.caption("No incidents so far.")
        else:
            counts = incidents["root_cause"].map(ui.words).value_counts().rename_axis("cause").reset_index(name="incidents")
            ui.bars(counts, "cause", "incidents", "incidents")
    with ui.card("Latest incidents"):
        _incident_table(incidents.head(8))


def monitoring() -> None:
    st.title("Pipeline monitoring")
    batches = _require_batches()
    options = sorted(batches["status"].unique())
    chosen = st.multiselect("Status", options, default=options, format_func=ui.status)
    shown = batches[batches["status"].isin(chosen)]
    if shown.empty:
        st.caption("No batch has the selected status.")
        return
    left, right = st.columns(2)
    with left, ui.card("Processing time per batch"):
        ui.lines(shown, "sequence", "total_ms", "batch number", "milliseconds")
    with right, ui.card("Records received and loaded"):
        long = shown.melt("sequence", ["received", "loaded"], "kind", "records")
        long["kind"] = long["kind"].str.capitalize()
        ui.lines(long, "sequence", "records", "batch number", "records", "kind", ["Received", "Loaded"],
                 colours=(ui.NEUTRAL, ui.ACCENT))
    st.subheader("Batch history")
    view = shown.iloc[::-1].assign(
        status=lambda f: f["status"].map(ui.status),
        quality=lambda f: [ui.percent(l / r) if r else "–" for l, r in zip(f["loaded"], f["received"])])
    ui.table(view[["sequence", "batch_id", "source_name", "status", "received", "loaded", "quarantined", "duplicates_removed",
                   "quality", "total_ms", "started_at"]].rename(columns={
                       "sequence": "No.", "batch_id": "Batch", "source_name": "File", "status": "Status", "received": "Received",
                       "loaded": "Loaded", "quarantined": "Quarantined", "duplicates_removed": "Duplicates removed",
                       "quality": "Share loaded", "total_ms": "Time (ms)", "started_at": "Started (UTC)"}),
             **{"Time (ms)": st.column_config.NumberColumn(format="%.0f")})
    batch_id = st.selectbox("Verification checks for batch", shown["batch_id"].iloc[::-1])
    checks = data.query("SELECT check_name, passed, expected, actual FROM verification_checks WHERE batch_id=? ORDER BY id", (batch_id,))
    if checks.empty:
        st.caption("No checks: nothing from this batch was staged.")
    else:
        checks["passed"] = checks["passed"].map(lambda v: ui.check(bool(v)))
        checks["check_name"] = checks["check_name"].map(ui.words)
        ui.table(checks.rename(columns={"check_name": "Check", "passed": "Result", "expected": "Expected", "actual": "Actual"}))


def quality() -> None:
    st.title("Data quality")
    _require_batches()
    findings, profiles, schema = data.findings(), data.profiles(), data.schema_changes()

    def rows(*codes: str) -> int:
        return int(findings.loc[findings["code"].isin(codes), "affected"].sum())

    ui.tiles([
        ("Missing required values", f"{rows('quality.null_required'):,}", "cells"),
        ("Duplicate rows", f"{rows('quality.duplicate_exact', 'quality.duplicate_replayed', 'quality.duplicate_conflict'):,}", "copies and conflicts"),
        ("Invalid values", f"{rows('quality.type_invalid', 'quality.date_invalid', 'quality.range', 'quality.category'):,}", "type, date, range, category"),
        ("Unreadable rows", f"{rows('ingest.corrupt_rows'):,}", "could not be parsed"),
        ("Schema changes", f"{len(schema):,}", f"{int(schema['breaking'].sum()) if len(schema) else 0} breaking"),
    ])
    st.caption("Totals count symptoms as detected, before any repair. A batch inspected twice during recovery can add symptoms found in the second pass.")
    if not profiles.empty:
        st.subheader("Trends by batch")
        names = [c for c in profiles.columns if c.startswith("missing:")]
        column = st.selectbox("Missing values in", names, index=names.index("missing:customer_segment") if "missing:customer_segment" in names else 0,
                              format_func=lambda c: c.split(":", 1)[1])
        left, right = st.columns(2)
        with left, ui.card("Share of missing values"):
            ui.lines(profiles.rename(columns={column: "share"}), "sequence", "share", "batch number", "missing", fmt=".1%")
        with right, ui.card("Share of exact duplicates"):
            ui.lines(profiles, "sequence", "duplicates", "batch number", "duplicates", fmt=".1%")
    st.subheader("Schema changes")
    if schema.empty:
        st.caption("Every batch matched the contract.")
    else:
        schema["breaking"] = schema["breaking"].map({True: "Yes", False: "No"})
        ui.table(schema.rename(columns={"batch_id": "Batch", "observed_at": "Observed (UTC)", "kind": "Change", "column": "Column",
                                        "severity": "Severity", "breaking": "Breaking", "detail": "Detail"}))
    st.subheader("All findings")
    ui.table(findings.iloc[::-1][["batch_id", "code", "column_name", "affected", "ratio", "message"]].assign(
        ratio=lambda f: f["ratio"] * 100).rename(columns={
            "batch_id": "Batch", "code": "Signal", "column_name": "Column", "affected": "Rows", "ratio": "Share (%)", "message": "Detail"}),
        **{"Share (%)": st.column_config.NumberColumn(format="%.1f")})


def _incident_table(frame: pd.DataFrame) -> None:
    if frame.empty:
        st.caption("No incidents.")
        return
    view = pd.DataFrame({
        "Detected (UTC)": frame["detected_at"], "Incident": frame["incident_id"], "Batch": frame["batch_id"],
        "Root cause": frame["root_cause"].map(ui.words), "Severity": frame["severity"].str.capitalize(),
        "Evidence score": frame["confidence"], "Rows affected": frame["affected"],
        "Strategy": frame["strategy"].map(ui.words), "Status": frame["status"].map(ui.status)})
    ui.table(view, **{"Evidence score": st.column_config.NumberColumn(format="%.2f")})


def incident_page() -> None:
    st.title("Incident management")
    _require_batches()
    incidents = data.incidents()
    if incidents.empty:
        st.info("No incidents have been recorded.")
        return
    a, b, c = st.columns(3)
    severity = a.multiselect("Severity", ["LOW", "MEDIUM", "HIGH", "CRITICAL"], format_func=str.capitalize, placeholder="All")
    category = b.multiselect("Failure category", sorted(incidents["category"].unique()), format_func=ui.words, placeholder="All")
    state = c.multiselect("Status", sorted(incidents["status"].unique()), format_func=ui.status, placeholder="All")
    for column, chosen in (("severity", severity), ("category", category), ("status", state)):
        if chosen:
            incidents = incidents[incidents[column].isin(chosen)]
    _incident_table(incidents)
    if incidents.empty:
        return
    st.subheader("Incident detail")
    causes = dict(zip(incidents["incident_id"], incidents["root_cause"]))
    chosen_id = st.selectbox("Incident", list(causes), format_func=lambda i: f"{i} · {ui.words(causes[i])}")
    row = incidents[incidents["incident_id"] == chosen_id].iloc[0]
    ui.tiles([
        ("Root cause", ui.words(row["root_cause"]), f"category: {ui.words(row['category']).lower()}"),
        ("Severity", row["severity"].capitalize(), f"{row['affected']:,} rows affected"),
        ("Evidence score", f"{row['confidence']:.2f}", "0 to 1, not a probability"),
        ("Strategy", ui.words(row["strategy"]), f"{int(row['retry_count'])} retries"),
        ("Status", ui.words(row["status"]), f"verification: {ui.words(row['verification']).lower()}"),
        ("Recovery time", ui.milliseconds(row["recovery_ms"]), f"{int(row['records_quarantined']):,} rows quarantined"),
    ])
    st.markdown(f"**Why this diagnosis:** {row['explanation']}")
    st.markdown(f"**Recommended action:** {row['recommended_action']}")
    st.markdown(f"**Result:** {row['note']}")
    evidence = pd.DataFrame(json.loads(row["evidence"]))
    ui.table(evidence[["signal", "column", "affected", "strength", "message"]].rename(columns={
        "signal": "Signal", "column": "Column", "affected": "Rows", "strength": "Strength", "message": "Evidence"}))
    attempts = data.query("SELECT attempt, strategy, outcome, detail, duration_ms FROM recovery_attempts WHERE incident_id=? ORDER BY id", (chosen_id,))
    if not attempts.empty:
        st.markdown("**Recovery attempts**")
        attempts["strategy"], attempts["outcome"] = attempts["strategy"].map(ui.words), attempts["outcome"].map(ui.words)
        ui.table(attempts.rename(columns={"attempt": "Attempt", "strategy": "Strategy", "outcome": "Outcome", "detail": "Detail", "duration_ms": "Time (ms)"}),
                 **{"Time (ms)": st.column_config.NumberColumn(format="%.1f")})
    aside = data.query("SELECT row_number, disposition, reason, payload FROM quarantine_records WHERE incident_id=? ORDER BY row_number LIMIT 200", (chosen_id,))
    if not aside.empty:
        st.markdown("**Rows set aside** (first 200)")
        aside["disposition"] = aside["disposition"].map(ui.words)
        ui.table(aside.rename(columns={"row_number": "Source row", "disposition": "Disposition", "reason": "Reason", "payload": "Original record"}))


def recovery() -> None:
    st.title("Recovery analytics")
    batches, incidents = _require_batches(), data.incidents()
    if incidents.empty:
        st.info("No incidents have been recorded.")
        return
    recovered = batches[batches["status"] == "RECOVERED"]
    attempted = incidents[incidents["status"].isin(["RECOVERED", "FAILED"])]
    ui.tiles([
        ("Recovery success rate", ui.percent((attempted["status"] == "RECOVERED").mean() if len(attempted) else None),
         f"{len(attempted)} incidents where recovery was attempted"),
        ("Median recovery time", ui.milliseconds(recovered["recovery_ms"].median()), f"{len(recovered)} recovered batches"),
        ("Rows loaded after recovery", f"{int(recovered['loaded'].sum()):,}", "from recovered batches"),
        ("Rows quarantined", f"{int(recovered['quarantined'].sum()):,}", "kept for inspection"),
        ("Duplicates removed", f"{int(recovered['duplicates_removed'].sum()):,}", "exact copies"),
    ])
    st.subheader("Results by failure category")
    grouped = incidents.assign(
        ok=incidents["status"] == "RECOVERED", contained=incidents["status"] == "CONTAINED", failed=incidents["status"] == "FAILED",
        time=incidents["recovery_ms"].where(incidents["status"] == "RECOVERED")).groupby("category").agg(
            incidents=("ok", "size"), recovered=("ok", "sum"), contained=("contained", "sum"), failed=("failed", "sum"), time=("time", "mean")).reset_index()
    grouped["category"] = grouped["category"].map(ui.words)
    ui.table(grouped.rename(columns={"category": "Category", "incidents": "Incidents", "recovered": "Recovered",
                                     "contained": "Contained", "failed": "Failed", "time": "Mean recovery (ms)"}),
             **{"Mean recovery (ms)": st.column_config.NumberColumn(format="%.0f")})
    if recovered.empty:
        return
    left, right = st.columns(2)
    with left, ui.card("Recovery time distribution"):
        ui.show(alt.Chart(recovered).mark_bar(color=ui.ACCENT, cornerRadiusEnd=4, binSpacing=2).encode(
            x=alt.X("recovery_ms:Q", bin=alt.Bin(maxbins=20), title="milliseconds"), y=alt.Y("count():Q", title="batches", axis=alt.Axis(grid=False, labelExpr="datum.value % 1 ? '' : format(datum.value, ',d')")),
            tooltip=[alt.Tooltip("recovery_ms:Q", bin=alt.Bin(maxbins=20), title="Milliseconds"), alt.Tooltip("count():Q", title="Batches")]))
    with right, ui.card("Where the rows went"):
        totals = pd.DataFrame({"destination": ["Loaded", "Quarantined", "Duplicates removed"],
                               "rows": [int(recovered[c].sum()) for c in ("loaded", "quarantined", "duplicates_removed")]})
        ui.bars(totals, "destination", "rows", "rows")


def experiments() -> None:
    st.title("Experiment results")
    loaded = data.experiment_summary()
    if loaded is None:
        st.info("No results yet. Run the benchmark: `selfheal benchmark`")
        return
    summary, info = loaded
    env, detection, recovery_, integrity = info["environment"], summary["detection"], summary["recovery"], summary["integrity"]
    st.caption(f"Read from the results folder. Profile “{info['profile']}”, recorded {env['recorded_at'][:16].replace('T', ' ')} UTC, "
               f"Python {env['python']}, {env['ram_gb']} GB RAM, {env['logical_cpus']} logical CPUs.")
    ui.tiles([
        ("Faulty batches", f"{detection['injected_batches']}", f"{summary['scenario_count']} scenarios, {summary['variant_count']} variants"),
        ("Recall", ui.percent(detection["recall"]), f"{detection['missed']} missed"),
        ("Precision", ui.percent(detection["precision"]), f"{detection['false_positives']} false alarms in {detection['clean_batches']} clean batches"),
        ("Detection accuracy", ui.percent(detection["accuracy"]), f"F1 score {detection['f1']:.3f}"),
        ("Exact diagnosis", ui.percent(detection["exact_diagnosis_rate"]), "all causes right, none extra"),
        ("Automatic recovery", ui.percent(recovery_["automatic_recovery_rate"]), "of all faulty batches"),
        ("Mean time to recovery", ui.milliseconds(recovery_["mttr_ms"]), f"{recovery_['batches_recovered']} recovered batches"),
        ("Wrong rows after recovery", f"{integrity['wrong_rows_after_recovery']:,}", "against the clean original"),
    ])
    st.subheader("With and without self-healing")
    labels = {"unguarded": "No checks", "detect_only": "Detection only", "self_healing": "Self-healing"}
    rows = []
    for mode, name in labels.items():
        o = summary["outcomes_by_mode"][mode]
        for kind, count in (("Correct", o["rows_correct"] + o["rows_placeholder"]), ("Wrong, loaded", o["rows_wrong"]), ("Not loaded", o["rows_missing"])):
            rows.append({"mode": name, "kind": kind, "share": count / o["rows_expected"], "rows": count})
    frame, order = pd.DataFrame(rows), ["Correct", "Wrong, loaded", "Not loaded"]
    ui.show(alt.Chart(frame).mark_bar(cornerRadiusEnd=4).encode(
        x=alt.X("mode:N", sort=list(labels.values()), title=None, axis=alt.Axis(labelAngle=0)), xOffset=alt.XOffset("kind:N", sort=order),
        y=alt.Y("share:Q", title="share of original rows", axis=alt.Axis(format=".0%")),
        color=alt.Color("kind:N", sort=order, scale=alt.Scale(domain=order, range=[ui.ACCENT, ui.ORANGE, ui.NEUTRAL])),
        tooltip=["mode:N", "kind:N", alt.Tooltip("rows:Q", format=","), alt.Tooltip("share:Q", format=".1%")]), 300)
    st.caption("Same files in all three modes. “Wrong” includes surplus copies and rows that never existed, so shares can add up to more than 100%.")
    outcomes = pd.DataFrame(summary["outcomes_by_mode"]).rename(columns=labels)
    outcomes.insert(0, "Metric", [ui.words(i) for i in outcomes.index])
    ui.table(outcomes)

    st.subheader("Dataset size")
    scale = pd.DataFrame(summary["scalability"])
    names = {("batched", False): "Clean, 5,000-row files", ("batched", True): "Faults, 5,000-row files", ("single_file", True): "Faults, one large file"}
    scale["series"] = [names[(l, f)] for l, f in zip(scale["layout"], scale["faulty"])]
    metric = st.radio("Measure", ["seconds", "records_per_second", "detection_ms", "recovery_ms", "peak_memory_mb"], horizontal=True,
                      format_func={"seconds": "Processing time (s)", "records_per_second": "Throughput (records/s)", "detection_ms": "Detection per batch (ms)",
                                   "recovery_ms": "Recovery per faulty batch (ms)", "peak_memory_mb": "Peak memory (MB)"}.get)
    ui.lines(scale.dropna(subset=[metric]), "size", metric, "records", ui.words(metric).lower(), "series", list(names.values()), fmt=",.1f" if metric == "seconds" else ",.0f", height=300)

    st.subheader("Recovery strategies on identical inputs")
    strategies = pd.DataFrame(summary["strategies"])
    strategies["strategy"] = strategies["strategy"].map(ui.words)
    ui.table(strategies.rename(columns={"variant": "Fault", "strategy": "Strategy", "runs": "Runs", "truth_rows": "Original rows", "correct": "Correct",
                                        "placeholder": "Marked placeholder", "wrong": "Wrong", "missing": "Not loaded", "recovery_ms": "Recovery (ms)", "statuses": "Batch status"}))
    st.subheader("Detection by scenario variant")
    variants = pd.DataFrame(summary["per_variant"])
    ui.table(variants.rename(columns={"variant": "Variant", "runs": "Runs", "detected": "Detected", "diagnosed": "Exact diagnosis", "as_expected": "Expected outcome",
                                      "wrong_rows": "Wrong rows loaded", "expected_status": "Expected status", "statuses": "Actual status"}))


def _workspace_for(size: int) -> Path:
    """Volume is judged against past batches, so another batch size needs its own history."""
    with Pipeline(DEFAULT_WORKSPACE) as pipe:
        counts = [p["row_count"] for p in pipe.db.baseline_profiles(20)]
    if not counts or abs(sum(counts) / len(counts) / size - 1) <= 0.1:
        return DEFAULT_WORKSPACE
    return DEFAULT_WORKSPACE.parent / f"simulation_{size}"


def simulation() -> None:
    st.title("Failure simulation")
    st.write("Inject one controlled fault into a synthetic batch and watch the pipeline respond. The batch joins the history shown on the other pages.")
    scenarios = load_scenarios()
    groups: dict[str, list[str]] = {}
    for key, variant in scenarios.items():
        groups.setdefault(f"{variant.scenario_id} · {variant.title}", []).append(key)
    a, b, c = st.columns([3, 3, 2])
    group = a.selectbox("Failure scenario", list(groups))
    key = b.selectbox("Variant", groups[group], format_func=lambda k: k.split("/")[1].replace("_", " "))
    size = c.select_slider("Dataset size", [2500, 3000, 5000, 10000, 25000], value=3000)
    variant = scenarios[key]
    st.caption(f"Expected diagnosis: {', '.join(ui.words(x).lower() for x in variant.expected_causes)}. Expected outcome: {variant.expected_status.lower()}.")
    if st.button("Run simulation", type="primary"):
        with st.spinner("Processing…"):
            workspace = _workspace_for(size)
            with Pipeline(workspace) as pipe:
                missing = pipe.config.settings["anomaly"]["min_history"] - len(pipe.db.baseline_profiles(20))
                if missing > 0:
                    warm_up(pipe, 7, size, missing)
                outcome = run_simulation(pipe, variant, 7, next_batch_number(pipe), size)
        st.session_state["simulation"] = (key, outcome, workspace != DEFAULT_WORKSPACE)
    if "simulation" in st.session_state:
        _simulation_result(*st.session_state["simulation"])


def _simulation_result(key: str, outcome, separate: bool) -> None:
    result = outcome.result
    st.divider()
    st.subheader(f"Result: {ui.status(result.status)}")
    if separate:
        st.caption("This size differs from the main history, so the run used its own workspace and does not appear on the other pages.")
    ui.tiles([
        ("Scenario", key.split("/")[0], key.split("/")[1].replace("_", " ")),
        ("Records affected", f"{outcome.injected.affected:,}", "by the injected fault"),
        ("Received", f"{result.received:,}", "records"), ("Loaded", f"{result.loaded:,}", "records"),
        ("Set aside", f"{result.quarantined + result.duplicates_removed:,}", f"{result.quarantined} quarantined, {result.duplicates_removed} duplicates"),
        ("Detection", ui.milliseconds(result.detection_ms), f"{len(result.findings)} symptoms"),
        ("Recovery", ui.milliseconds(result.recovery_ms), "to verified output"),
    ])
    st.markdown("**1. Detection**")
    if result.findings:
        ui.table(pd.DataFrame([{"Signal": f.code, "Evidence": f.message} for f in result.findings]))
    else:
        st.warning("Nothing was detected. This variant is close to the detection limits, and the fault was loaded.")
    st.markdown("**2. Diagnosis and recovery**")
    if result.incidents:
        ui.table(pd.DataFrame([{"Root cause": ui.words(i.root_cause), "Severity": i.severity.capitalize(), "Evidence score": i.confidence,
                                "Strategy": ui.words(i.strategy), "Status": ui.status(i.status), "Detail": i.note} for i in result.incidents]))
    else:
        st.caption("No incident was raised.")
    st.markdown("**3. Verification**")
    if result.checks:
        ui.table(pd.DataFrame([{"Check": ui.words(c.name), "Result": ui.check(c.passed),
                                "Expected": str(c.expected), "Actual": str(c.actual)} for c in result.checks]))
    else:
        st.caption("Nothing was loaded, so there is no output to verify.")
    st.markdown(f"**4. Compared with expectations:** diagnosis {ui.check(outcome.detection_match, 'matches', 'differs')}, "
                f"outcome {ui.check(outcome.recovery_match, 'matches', 'differs')}.")
