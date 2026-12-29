"""Command line, demo, report and dashboard, all on real pipeline output."""

import json

import pandas as pd
import pytest

from selfheal import cli
from selfheal.benchmark.metrics import detection_metrics, wilson
from selfheal.benchmark.scoring import score_batch
from selfheal.dashboard import data


def test_demo_and_cli_commands(tmp_path, capsys):
    ws = ["--workspace", str(tmp_path / "ws")]
    assert cli.main([*ws, "demo"]) == 0
    assert "Every scene ended as expected: yes" in capsys.readouterr().out
    assert cli.main([*ws, "demo"]) == 0, "the demo must be repeatable in the same workspace"
    capsys.readouterr()
    assert cli.main([*ws, "incidents", "--limit", "1"]) == 0
    incident = capsys.readouterr().out.split()[1]
    assert cli.main([*ws, "incidents", incident]) == 0
    assert json.loads(capsys.readouterr().out)["incident_id"] == incident


def test_cli_generate_run_and_errors(tmp_path, capsys):
    ws = ["--workspace", str(tmp_path / "ws")]
    assert cli.main([*ws, "generate", "--output", str(tmp_path / "in"), "--batches", "2", "--size", "100", "--format", "jsonl"]) == 0
    assert cli.main([*ws, "run", str(tmp_path / "in")]) == 0
    assert capsys.readouterr().out.count("COMPLETED") == 2
    assert cli.main([*ws, "run", str(tmp_path / "absent.csv")]) == 2
    assert cli.main([*ws, "simulate", "nonsense"]) == 2


def test_truth_scoring_separates_correct_marked_wrong_and_missing(pipeline, clean, deliver):
    result = pipeline.process_file(deliver(clean.iloc[:190]))
    batch = (result.batch_id,)
    run = pipeline.db.conn.execute
    run("UPDATE records_processed SET amount=amount+1 WHERE source_row=1 AND batch_id=?", batch)
    run("UPDATE records_processed SET customer_segment='unknown' WHERE source_row=2 AND batch_id=?", batch)
    run("INSERT INTO records_processed SELECT * FROM records_processed WHERE source_row=3 AND batch_id=?", batch)
    score = score_batch(pipeline.db, result.batch_id, clean)
    assert (score.correct, score.placeholder, score.wrong, score.missing) == (188, 1, 2, 10)


def test_metric_definitions_on_a_hand_checked_example():
    cases = pd.DataFrame([
        ("a", "x", "x", 1, "x"), ("a", "x", "", 0, ""), ("a", "x|y", "x|z", 2, "x"), ("clean", "", "", 0, ""), ("clean", "", "z", 1, "z"),
    ], columns=["variant", "expected_causes", "actual_causes", "incidents", "naive_cause"])
    m = detection_metrics(cases)
    assert (m["detected"], m["missed"], m["false_positives"], m["true_negatives"]) == (2, 1, 1, 1)
    assert (m["precision"], m["recall"], m["accuracy"]) == pytest.approx((2 / 3, 2 / 3, 0.6), abs=1e-5)
    assert (m["cause_precision"], m["cause_recall"]) == (0.5, 0.5)
    assert wilson(50, 100) == pytest.approx([0.4038, 0.5962], abs=1e-3)


def test_stored_summary_can_be_recomputed_from_raw_rows(tmp_path):
    """Published numbers must follow from the published raw data."""
    from selfheal.benchmark.report import summarise
    from selfheal.benchmark.runner import RAW_FILES

    if not (data.RESULTS / "summary.json").exists():
        pytest.skip("no stored benchmark results")
    raw = {k: pd.read_csv(data.RESULTS / "raw" / f) for k, f in RAW_FILES.items()}
    assert json.loads(json.dumps(summarise(raw))) == json.loads((data.RESULTS / "summary.json").read_text(encoding="utf-8"))


PAGES = ["overview", "monitoring", "quality", "incident_page", "recovery", "experiments", "simulation"]


@pytest.fixture(scope="module")
def filled(tmp_path_factory):
    workspace = tmp_path_factory.mktemp("dash") / "ws"
    assert cli.main(["--workspace", str(workspace), "demo"]) == 0
    return workspace


def open_page(monkeypatch, workspace, page):
    from streamlit.testing.v1 import AppTest

    from selfheal.dashboard import pages

    monkeypatch.setattr(data, "DEFAULT_WORKSPACE", workspace)
    monkeypatch.setattr(pages, "DEFAULT_WORKSPACE", workspace)
    app = AppTest.from_string(f"from selfheal.dashboard import pages\npages.{page}()", default_timeout=60)
    app.run()
    assert not app.exception, app.exception
    return app


@pytest.mark.parametrize("page", PAGES)
def test_dashboard_page_renders_with_data(monkeypatch, filled, page):
    open_page(monkeypatch, filled, page)


@pytest.mark.parametrize("page", PAGES)
def test_dashboard_page_renders_without_data(monkeypatch, tmp_path, page):
    open_page(monkeypatch, tmp_path / "empty", page)


def test_dashboard_numbers_match_the_database(monkeypatch, filled, config):
    from selfheal.database import Database

    text = " ".join(m.value for m in open_page(monkeypatch, filled, "overview").markdown)
    db = Database(filled / "pipeline.db", config.contract)
    received, incidents = db.scalar("SELECT SUM(received) FROM batches"), db.scalar("SELECT COUNT(*) FROM incidents")
    db.close()
    assert f'<div class="v">{received:,}</div>' in text and f'<div class="v">{incidents}</div>' in text


def test_dashboard_simulation_runs_the_real_pipeline(monkeypatch, filled):
    app = open_page(monkeypatch, filled, "simulation")
    before = len(data.batches())
    app.button[0].click().run()
    assert not app.exception and len(data.batches()) == before + 1
    assert "Held" in " ".join(s.value for s in app.subheader)


def rendered_table(monkeypatch, frame, **formats):
    from selfheal.dashboard import ui

    out = []
    monkeypatch.setattr(ui.st, "html", out.append)
    monkeypatch.setattr(ui.st, "caption", out.append)
    ui.table(frame, **formats)
    return out


def test_table_escapes_text_from_incoming_files(monkeypatch):
    hostile = '<img src=x onerror="alert(1)">'
    frame = pd.DataFrame({name: [hostile] for name in ("Original record", "Detail", "Status", "Severity", "Other", hostile)})
    text = rendered_table(monkeypatch, frame)[0]
    assert "<img" not in text and text.count("&lt;img") >= 6


def test_table_formats_values(monkeypatch):
    frame = pd.DataFrame({"Rows": [12345, 0], "Time (ms)": [3.456, None], "Share loaded": ["88.5%", "–"],
                          "Status": ["RECOVERED, HELD", "✓ Completed"], "Observed (UTC)": ["2026-12-27T19:24:26.977+00:00", None]})
    text = rendered_table(monkeypatch, frame, **{"Time (ms)": "%.1f"})[0]
    for expected in (">12,345<", ">3.5<", "width:88%", "↻ Recovered", "‖ Held", "✓ Completed", ">2026-12-27 19:24:26<", ">–<"):
        assert expected in text, expected


def test_long_table_says_that_it_is_cut(monkeypatch):
    out = rendered_table(monkeypatch, pd.DataFrame({"Rows": range(250)}))
    assert out[0].count("<tr>") == 201 and out[1] == "Showing 200 of 250 rows."


@pytest.mark.parametrize("label, value, tone", [
    ("Failed recoveries", "0", "good"), ("Failed recoveries", "2", "critical"), ("Contained incidents", "3", "warning"),
    ("Severity", "Critical", "critical"), ("Status", "Recovered", "good"), ("Average recovery time", "–", "sand")])
def test_tile_colour_follows_the_value(label, value, tone):
    from selfheal.dashboard import ui

    assert ui._tone(ui.TILE_STYLE[label][0], value) == tone


def test_every_tile_has_its_own_style():
    import re
    from pathlib import Path

    from selfheal.dashboard import pages, ui

    blocks = re.findall(r"ui\.tiles\(\[(.*?)\n    \]\)", Path(pages.__file__).read_text(encoding="utf-8"), re.S)
    labels = {label for block in blocks for label in re.findall(r'(?:^|[ (])\("([A-Z][^"]*)", ', block)}
    assert len(blocks) == 6 and labels == set(ui.TILE_STYLE)
