"""Command line interface: python -m selfheal <command>."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from .config import DEFAULT_WORKSPACE, PROJECT_ROOT
from .generation import generate_clean_batch, serialise, write_text
from .ingestion import IngestionError
from .injection import load_scenarios
from .models import BatchResult
from .pipeline import Pipeline
from .simulation import next_batch_number, run_simulation, warm_up


def describe(result: BatchResult) -> str:
    if result.skipped:
        return f"{result.batch_id}  skipped, already handled ({result.status})"
    line = (f"{result.batch_id or '-':<14}  {result.status:<9}  received {result.received}, loaded {result.loaded}, "
            f"quarantined {result.quarantined}, duplicates removed {result.duplicates_removed}")
    for i in result.incidents:
        line += f"\n    {i.incident_id}  {i.root_cause} (evidence score {i.confidence}) -> {i.strategy}: {i.status}. {i.note}"
    return line + (f"\n    error: {result.error}" if result.error else "")


def cmd_generate(args: argparse.Namespace) -> int:
    for n in range(args.batches):
        frame = generate_clean_batch(args.seed, args.start + n, args.size)
        extension = "csv" if args.format == "csv" else "jsonl"
        print(write_text(args.output / f"transactions_{args.start + n:04d}.{extension}", serialise(frame, args.format)))
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    with Pipeline(args.workspace) as pipe:
        results = pipe.process_directory(args.path) if args.path.is_dir() else [pipe.process_file(args.path)]
    print("\n".join(map(describe, results)))
    return 0 if all(r.error is None for r in results) else 1


def cmd_simulate(args: argparse.Namespace) -> int:
    scenarios = load_scenarios()
    if args.scenario not in scenarios:
        print("Choose one of:\n  " + "\n  ".join(f"{k:<32} {v.title}" for k, v in scenarios.items()))
        return 2
    with Pipeline(args.workspace) as pipe:
        needed = pipe.config.settings["anomaly"]["min_history"] - len(pipe.db.baseline_profiles(20))
        if needed > 0:
            print(f"Loading {needed} clean batches first, to give the statistical checks a baseline.")
            warm_up(pipe, args.seed, args.size, needed)
        outcome = run_simulation(pipe, scenarios[args.scenario], args.seed, next_batch_number(pipe), args.size)
    print(describe(outcome.result))
    print(f"diagnosis as expected: {outcome.detection_match}; outcome as expected: {outcome.recovery_match}")
    return 0


def cmd_incidents(args: argparse.Namespace) -> int:
    with Pipeline(args.workspace) as pipe:
        if args.id:
            rows = pipe.db.rows("SELECT * FROM incidents WHERE incident_id=?", (args.id,))
            if not rows:
                print(f"no incident {args.id}")
                return 1
            record = rows[0]
            record["evidence"] = json.loads(record["evidence"])
            record["attempts"] = pipe.db.rows("SELECT attempt, strategy, outcome, detail, duration_ms FROM recovery_attempts WHERE incident_id=?", (args.id,))
            print(json.dumps(record, indent=2))
            return 0
        rows = pipe.db.rows("SELECT * FROM incidents ORDER BY rowid DESC LIMIT ?", (args.limit,))
    for r in rows:
        print(f"{r['detected_at']}  {r['incident_id']}  {r['batch_id']}  {r['severity']:<8}  {r['root_cause']:<28}  {r['strategy'] or '-':<20}  {r['status']}")
    print(f"{len(rows)} incidents")
    return 0


def cmd_quarantine(args: argparse.Namespace) -> int:
    with Pipeline(args.workspace) as pipe:
        for r in pipe.db.rows("SELECT * FROM quarantine_records WHERE batch_id=? ORDER BY row_number LIMIT ?", (args.batch_id, args.limit)):
            print(f"row {r['row_number']:<6} {r['disposition']:<17} {r['reason']:<45} {r['payload']}")
    return 0


def cmd_release(args: argparse.Namespace) -> int:
    with Pipeline(args.workspace) as pipe:
        print(describe(pipe.release(args.batch_id)))
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    from .demo import run_demo

    return run_demo(args.workspace, pause=args.pause)


def cmd_benchmark(args: argparse.Namespace) -> int:
    from .benchmark.runner import build_report, run_benchmark

    default = PROJECT_ROOT / "results" if args.profile == "full" else PROJECT_ROOT / "runtime" / "quick_results"
    output = args.output or default
    build_report(output) if args.report_only else run_benchmark(args.profile, output)
    print(f"results written to {output}")
    return 0


def cmd_dashboard(args: argparse.Namespace) -> int:
    app = Path(__file__).parent / "dashboard" / "app.py"
    return subprocess.call([sys.executable, "-m", "streamlit", "run", str(app), "--server.port", str(args.port),
                            "--server.address", "127.0.0.1", "--browser.gatherUsageStats", "false",
                            *(["--server.headless", "true"] if args.no_browser else [])], cwd=PROJECT_ROOT)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="selfheal", description="Self-healing data pipeline")
    parser.add_argument("--workspace", type=Path, default=DEFAULT_WORKSPACE, help="folder for raw files and the database")
    sub = parser.add_subparsers(dest="command", required=True)

    def add(name: str, func, text: str) -> argparse.ArgumentParser:
        command = sub.add_parser(name, help=text)
        command.set_defaults(func=func)
        return command

    p = add("generate", cmd_generate, "write clean sample files")
    p.add_argument("--output", type=Path, default=PROJECT_ROOT / "runtime" / "samples")
    p.add_argument("--batches", type=int, default=8)
    p.add_argument("--size", type=int, default=5000)
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--start", type=int, default=1)
    p.add_argument("--format", choices=["csv", "jsonl"], default="csv")
    p = add("run", cmd_run, "process a file or a folder")
    p.add_argument("path", type=Path)
    p = add("simulate", cmd_simulate, "inject one failure scenario")
    p.add_argument("scenario", nargs="?", default="")
    p.add_argument("--size", type=int, default=3000)
    p.add_argument("--seed", type=int, default=7)
    p = add("incidents", cmd_incidents, "list incidents or show one")
    p.add_argument("id", nargs="?")
    p.add_argument("--limit", type=int, default=20)
    p = add("quarantine", cmd_quarantine, "show rows set aside for a batch")
    p.add_argument("batch_id")
    p.add_argument("--limit", type=int, default=20)
    p = add("release", cmd_release, "load a held batch after checking it")
    p.add_argument("batch_id")
    p = add("demo", cmd_demo, "guided demonstration from start to finish")
    p.add_argument("--pause", action="store_true", help="wait for Enter between steps")
    p = add("benchmark", cmd_benchmark, "run experiments A to E")
    p.add_argument("--profile", choices=["full", "quick"], default="full")
    p.add_argument("--output", type=Path)
    p.add_argument("--report-only", action="store_true", help="rebuild tables and charts from stored raw rows")
    p = add("dashboard", cmd_dashboard, "start the dashboard")
    p.add_argument("--port", type=int, default=8502)
    p.add_argument("--no-browser", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (IngestionError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
