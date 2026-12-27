"""One scalability run in its own process. Prints a JSON line."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import psutil

from ..generation import write_text
from ..injection import build_batch, load_scenarios
from ..pipeline import Pipeline


def main() -> None:
    job = json.loads(sys.argv[1])
    workspace, variant = Path(job["workspace"]), load_scenarios()["S19/duplicates_and_bad_dates"]
    chunk = job["size"] if job["layout"] == "single_file" else job["batch_size"]
    files = []
    for n in range(job["size"] // chunk):
        # Exact sizes: no jitter in the count, so records per run match the label.
        fault = variant if job["faulty"] and n % job["fault_every"] == 0 else None
        files.append((write_text(workspace / "in" / f"{n:03d}.csv", build_batch(fault, 400 + job["repeat"], n, chunk).text)))
    process = psutil.Process()
    before = process.memory_info().rss
    started = time.perf_counter()
    with Pipeline(workspace / "ws") as pipe:
        results = [pipe.process_file(f) for f in files]
    seconds = time.perf_counter() - started
    memory = process.memory_info()
    recovered = [r for r in results if r.recovery_ms is not None]
    received = sum(r.received for r in results)
    print(json.dumps({
        "repeat": job["repeat"], "size": job["size"], "layout": job["layout"], "faulty": job["faulty"],
        "batches": len(files), "faulty_batches": len(recovered), "received": received,
        "loaded": sum(r.loaded for r in results), "statuses": "|".join(sorted({r.status for r in results})),
        "seconds": round(seconds, 4), "records_per_second": round(received / seconds, 1),
        "seconds_per_batch": round(seconds / len(files), 4),
        "detection_ms_per_batch": round(sum(r.detection_ms for r in results) / len(results), 2),
        "recovery_ms_per_faulty_batch": round(sum(r.recovery_ms for r in recovered) / len(recovered), 2) if recovered else None,
        "rss_before_mb": round(before / 2**20, 1),
        # peak_wset is Windows-only; elsewhere the final RSS is reported.
        "peak_memory_mb": round(getattr(memory, "peak_wset", memory.rss) / 2**20, 1),
    }))


if __name__ == "__main__":
    main()
