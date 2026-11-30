"""Mixed-language large-project benchmark (Python, TS/TSX, JS, MD, JSON, YAML, SQL, SH)."""

from __future__ import annotations

import json
import resource
import tempfile
import time
from pathlib import Path

from context_memory.app import ContextMemoryApp


def _populate_mixed_repo(proj: Path, count: int) -> None:
    (proj / "package.json").write_text(
        json.dumps({"name": "mixed-bench", "dependencies": {"react": "^19.0.0", "zod": "^3.24.0"}}),
        encoding="utf-8",
    )
    (proj / "pyproject.toml").write_text('[project]\nname = "mixed-backend"\n', encoding="utf-8")
    (proj / "node_modules" / "pkg").mkdir(parents=True)
    (proj / "node_modules" / "pkg" / "index.js").write_text("module.exports = {};\n", encoding="utf-8")
    (proj / ".env").write_text("SECRET=bench\n", encoding="utf-8")
    (proj / "tsconfig.tsbuildinfo").write_text("{}", encoding="utf-8")

    dirs = ["backend", "frontend/src/components", "frontend/src/services", "docs", "config", "db", "scripts"]
    for d in dirs:
        (proj / d).mkdir(parents=True, exist_ok=True)

    for i in range(count):
        mod = i % 8
        if mod == 0:
            (proj / "backend" / f"svc_{i:05d}.py").write_text(
                f'"""Backend service {i}."""\nclass Handler{i}:\n    def handle(self):\n        return {i}\n',
                encoding="utf-8",
            )
        elif mod == 1:
            (proj / "frontend/src/components" / f"Comp_{i:05d}.tsx").write_text(
                f"import React from 'react';\nimport {{ api_{i + 1} }} from '../services/api_{i + 1:05d}';\n"
                f"export function Comp{i}() {{ return api_{i + 1}(); }}\n",
                encoding="utf-8",
            )
        elif mod == 2:
            (proj / "frontend/src/services" / f"api_{i:05d}.ts").write_text(
                f"export function api_{i}() {{ return {i}; }}\n",
                encoding="utf-8",
            )
        elif mod == 3:
            (proj / "frontend/src/services" / f"util_{i:05d}.js").write_text(
                f"export function util_{i}(x) {{ return x + {i}; }}\n",
                encoding="utf-8",
            )
        elif mod == 4:
            (proj / "docs" / f"doc_{i:05d}.md").write_text(
                f"# Guide {i}\n\nService {i} must validate auth tokens before processing.\n",
                encoding="utf-8",
            )
        elif mod == 5:
            (proj / "config" / f"cfg_{i:05d}.yaml").write_text(
                f"service: svc_{i}\nretries: 3\n",
                encoding="utf-8",
            )
        elif mod == 6:
            (proj / "db" / f"mig_{i:05d}.sql").write_text(
                f"CREATE TABLE IF NOT EXISTS t_{i} (id TEXT PRIMARY KEY);\n",
                encoding="utf-8",
            )
        else:
            (proj / "scripts" / f"run_{i:05d}.sh").write_text(
                f"#!/usr/bin/env bash\necho 'step {i}'\n",
                encoding="utf-8",
            )


def run_mixed_benchmark(counts: tuple[int, ...] = (1000, 5000, 10000, 50000)) -> None:
    for count in counts:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            proj = root / f"mixed_{count}"
            proj.mkdir()
            _populate_mixed_repo(proj, count)

            db_path = root / f"mixed_{count}.db"
            cm = ContextMemoryApp.create(db_path=db_path)

            t0 = time.perf_counter()
            res = cm.projects.initialize(str(proj))
            init_ms = (time.perf_counter() - t0) * 1000.0
            pid = res["project_id"]

            t0 = time.perf_counter()
            cm.projects.sync(pid, verification_mode="metadata_only")
            meta_ms = (time.perf_counter() - t0) * 1000.0

            t0 = time.perf_counter()
            cm.projects.sync(pid, verification_mode="full")
            full_ms = (time.perf_counter() - t0) * 1000.0

            (proj / "backend" / "svc_00000.py").write_text(
                '"""Backend service 0 v2."""\nclass Handler0:\n    def handle_v2(self):\n        return 99\n',
                encoding="utf-8",
            )
            t0 = time.perf_counter()
            cm.indexer.sync_single_file(pid, proj, "backend/svc_00000.py")
            single_ms = (time.perf_counter() - t0) * 1000.0

            latencies: list[float] = []
            for k in range(20):
                t0 = time.perf_counter()
                cm.context.retrieve(pid, f"Handler{(k * 80) % count} auth tokens")
                latencies.append((time.perf_counter() - t0) * 1000.0)
            latencies.sort()
            med = latencies[len(latencies) // 2]
            p95 = latencies[int(len(latencies) * 0.95)]
            db_mb = db_path.stat().st_size / (1024 * 1024)
            rss_mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0

            print(
                f"[MIXED {count:>5}] init={init_ms:8.1f}ms | meta_sync={meta_ms:6.1f}ms | "
                f"full_sync={full_ms:7.1f}ms | single_edit={single_ms:5.1f}ms | "
                f"retrieve_med={med:4.1f}ms | retrieve_p95={p95:4.1f}ms | "
                f"db={db_mb:5.2f}MB | rss={rss_mb:5.1f}MB"
            )
            cm.shutdown()


if __name__ == "__main__":
    run_mixed_benchmark()
