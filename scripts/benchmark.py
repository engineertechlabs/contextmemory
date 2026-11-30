"""Standalone large-project benchmark for 1,000 to 50,000 files."""

from __future__ import annotations

import resource
import tempfile
import time
from pathlib import Path

from context_memory.app import ContextMemoryApp


def run_benchmark(counts: tuple[int, ...] = (1000, 5000, 10000, 50000)) -> None:
    for count in counts:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            proj = root / f"proj_{count}"
            proj.mkdir()
            for i in range(count):
                (proj / f"mod_{i:05d}.py").write_text(
                    f'"""Module {i}."""\ndef fn_{i}():\n    return {i}\n',
                    encoding="utf-8",
                )
            db_path = root / f"bench_{count}.db"
            cm = ContextMemoryApp.create(db_path=db_path)

            t0 = time.perf_counter()
            res = cm.projects.initialize(str(proj))
            init_ms = (time.perf_counter() - t0) * 1000.0
            pid = res["project_id"]

            t0 = time.perf_counter()
            cm.projects.sync(pid, verification_mode="metadata_only")
            meta_sync_ms = (time.perf_counter() - t0) * 1000.0

            t0 = time.perf_counter()
            cm.projects.sync(pid, verification_mode="full")
            full_sync_ms = (time.perf_counter() - t0) * 1000.0

            (proj / "mod_00001.py").write_text('"""Mod 1 v2."""\ndef fn_1_v2():\n    return 2\n', encoding="utf-8")
            t0 = time.perf_counter()
            cm.indexer.sync_single_file(pid, proj, "mod_00001.py")
            single_ms = (time.perf_counter() - t0) * 1000.0

            (proj / "mod_00002.py").unlink()
            t0 = time.perf_counter()
            cm.indexer.sync_single_file(pid, proj, "mod_00002.py")
            del_ms = (time.perf_counter() - t0) * 1000.0

            latencies: list[float] = []
            for k in range(20):
                t0 = time.perf_counter()
                cm.context.retrieve(pid, f"fn_{(k * 37) % count}")
                latencies.append((time.perf_counter() - t0) * 1000.0)
            latencies.sort()
            median_ms = latencies[len(latencies) // 2]
            p95_ms = latencies[int(len(latencies) * 0.95)]
            db_mb = db_path.stat().st_size / (1024 * 1024)
            rss_mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0

            print(
                f"[{count:>5} files] init={init_ms:8.1f}ms | meta_sync={meta_sync_ms:6.1f}ms | "
                f"full_sync={full_sync_ms:7.1f}ms | single_edit={single_ms:5.1f}ms | "
                f"single_del={del_ms:5.1f}ms | retrieve_med={median_ms:4.1f}ms | "
                f"retrieve_p95={p95_ms:4.1f}ms | db={db_mb:5.2f}MB | rss={rss_mb:5.1f}MB"
            )
            cm.shutdown()


if __name__ == "__main__":
    run_benchmark()
