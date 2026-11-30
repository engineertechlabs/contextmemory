"""Performance benchmarks for indexing, incremental sync, and concurrent retrieval."""

from __future__ import annotations

import threading
import time
from pathlib import Path

from context_memory.app import ContextMemoryApp


def test_performance_benchmarks_100_files(tmp_path: Path, capsys) -> None:
    proj = tmp_path / "perf_proj"
    proj.mkdir()
    for i in range(100):
        (proj / f"module_{i:03d}.py").write_text(
            f'"""Module {i}."""\nclass Service{i}:\n    def run(self):\n        return {i}\n',
            encoding="utf-8",
        )

    db_path = tmp_path / "perf.db"
    cm = ContextMemoryApp.create(db_path=db_path)

    # 1. Initial indexing
    t0 = time.perf_counter()
    init_res = cm.projects.initialize(str(proj))
    init_ms = (time.perf_counter() - t0) * 1000.0
    pid = init_res["project_id"]
    assert init_res["project_metadata"]["indexed_files"] == 100

    # 2. Unchanged project sync (fast preliminary check)
    t0 = time.perf_counter()
    sync_unchanged = cm.projects.sync(pid, force=False)
    unchanged_ms = (time.perf_counter() - t0) * 1000.0
    assert sync_unchanged["changed_files"] == []
    assert len(sync_unchanged["unchanged_files"]) == 100

    # 3. Single-file modification
    (proj / "module_042.py").write_text(
        '"""Module 42 updated."""\nclass Service42:\n    def run_v2(self):\n        return 42\n',
        encoding="utf-8",
    )
    t0 = time.perf_counter()
    single_status = cm.indexer.sync_single_file(pid, proj, "module_042.py")
    single_ms = (time.perf_counter() - t0) * 1000.0
    assert single_status == "updated"

    # 4. Context retrieval
    t0 = time.perf_counter()
    pkg = cm.context.retrieve(pid, "Service42 run_v2")
    retrieve_ms = (time.perf_counter() - t0) * 1000.0
    assert pkg["relevant_file_summaries"]

    # 5. Concurrent retrieval (4 threads)
    t0 = time.perf_counter()
    errors: list[Exception] = []

    def _reader() -> None:
        try:
            cm.context.retrieve(pid, "Service42 run_v2")
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=_reader) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    concurrent_ms = (time.perf_counter() - t0) * 1000.0
    assert not errors

    print(
        f"\n[BENCHMARK 100 files] init={init_ms:.1f}ms, unchanged_sync={unchanged_ms:.1f}ms, "
        f"single_file={single_ms:.1f}ms, retrieve={retrieve_ms:.1f}ms, concurrent_4x={concurrent_ms:.1f}ms"
    )


def test_scale_benchmarks_1000_5000_10000_files(tmp_path: Path) -> None:
    import resource

    for count in (1000, 5000, 10000):
        proj = tmp_path / f"scale_{count}"
        proj.mkdir()
        for i in range(count):
            (proj / f"mod_{i:05d}.py").write_text(
                f'"""Module {i}."""\ndef fn_{i}():\n    return {i}\n',
                encoding="utf-8",
            )
        db_path = tmp_path / f"scale_{count}.db"
        cm = ContextMemoryApp.create(db_path=db_path)

        t0 = time.perf_counter()
        res = cm.projects.initialize(str(proj))
        init_ms = (time.perf_counter() - t0) * 1000.0
        pid = res["project_id"]
        assert res["project_metadata"]["indexed_files"] == count

        t0 = time.perf_counter()
        cm.projects.sync(pid, force=False)
        unchanged_ms = (time.perf_counter() - t0) * 1000.0

        # Single-file modification + deletion
        (proj / "mod_00001.py").write_text('"""Module 1 v2."""\ndef fn_1_v2():\n    return 1\n', encoding="utf-8")
        t0 = time.perf_counter()
        cm.indexer.sync_single_file(pid, proj, "mod_00001.py")
        single_ms = (time.perf_counter() - t0) * 1000.0

        latencies: list[float] = []
        for k in range(20):
            t0 = time.perf_counter()
            cm.context.retrieve(pid, f"fn_{k * 50}")
            latencies.append((time.perf_counter() - t0) * 1000.0)
        latencies.sort()
        median_ms = latencies[len(latencies) // 2]
        p95_ms = latencies[int(len(latencies) * 0.95)]
        db_mb = db_path.stat().st_size / (1024 * 1024)
        rss_mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0
        print(
            f"[SCALE {count} files] init={init_ms:.1f}ms, unchanged_sync={unchanged_ms:.1f}ms, "
            f"single_file={single_ms:.1f}ms, retrieve_median={median_ms:.1f}ms, "
            f"retrieve_p95={p95_ms:.1f}ms, db={db_mb:.2f}MB, max_rss={rss_mb:.1f}MB"
        )
        cm.shutdown()
