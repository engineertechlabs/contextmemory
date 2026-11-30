"""Freshness-aware context retrieval and explainability engine."""

from __future__ import annotations

import hashlib
import re
import time
import uuid
from pathlib import Path
from typing import Any

from context_memory.config.settings import Settings
from context_memory.core.ranking_engine import RankingEngine, estimate_tokens
from context_memory.indexing.file_indexer import FileIndexer
from context_memory.indexing.file_watcher import SyncWorker
from context_memory.retrieval.context_builder import ContextBuilder
from context_memory.retrieval.fulltext import FullTextSearch
from context_memory.retrieval.query_planner import analyze_query
from context_memory.storage.database import utc_now_iso
from context_memory.storage.repositories.analytics import AnalyticsRepository
from context_memory.storage.repositories.dirty_files import DirtyFileRepository
from context_memory.storage.repositories.files import FileRepository
from context_memory.storage.repositories.memories import MemoryRepository
from context_memory.storage.repositories.projects import ProjectRepository

_QUERY_SECRET_RE = re.compile(
    r"(sk-[A-Za-z0-9_-]{12,}|ghp_[A-Za-z0-9]{16,}|AIza[0-9A-Za-z_-]{20,}|Bearer\s+[A-Za-z0-9._-]+|"
    r"(?:api_?key|token|secret|password|passwd)\s*[:=]\s*\S+)",
    re.IGNORECASE,
)


def redact_query_preview(query: str, max_len: int = 240) -> str:
    """Redact credentials/secrets from stored query previews."""
    cleaned = _QUERY_SECRET_RE.sub("[REDACTED]", query or "")
    return cleaned.strip()[:max_len]


class ContextEngine:
    """Orchestrates freshness-aware context retrieval, ranking, budgeting, and explanation."""

    def __init__(
        self,
        settings: Settings,
        project_repo: ProjectRepository,
        file_repo: FileRepository,
        memory_repo: MemoryRepository,
        analytics_repo: AnalyticsRepository,
        dirty_repo: DirtyFileRepository,
        indexer: FileIndexer,
        sync_worker: SyncWorker,
        fts: FullTextSearch,
        ranking: RankingEngine,
        builder: ContextBuilder,
    ) -> None:
        self.settings = settings
        self.project_repo = project_repo
        self.file_repo = file_repo
        self.memory_repo = memory_repo
        self.analytics_repo = analytics_repo
        self.dirty_repo = dirty_repo
        self.indexer = indexer
        self.sync_worker = sync_worker
        self.fts = fts
        self.ranking = ranking
        self.builder = builder

    def retrieve(
        self,
        project_id: str,
        task_description: str,
        context_budget: int | None = None,
        include_categories: list[str] | None = None,
        session_id: str | None = None,
        actual_agent_input_tokens: int | None = None,
        source_tokens_read: int | None = None,
        *,
        agent_id: str | None = None,
        task_id: str | None = None,
        record_telemetry: bool = True,
        ranking_mode: str = "m85_optimized",
    ) -> dict[str, Any]:
        """Build a freshness-verified, budgeted, task-specific context package."""
        t0 = time.perf_counter()
        started_at = utc_now_iso()

        # 1. Validate project
        project = self.project_repo.get_by_id(project_id)
        if not project:
            raise ValueError(f"Unknown project_id: {project_id}")
        root_path = Path(project["root_path"])

        # 2 & 3. Check dirty-file state and synchronize pending changes
        if self.dirty_repo.count_pending(project_id) > 0:
            self.sync_worker.wait_until_clean(project_id, timeout=self.settings.sync_timeout_seconds)

        # 4 & 5. Plan query and search file summaries
        qplan = analyze_query(task_description)
        fts_files = self.fts.search_file_summaries(
            project_id=project_id, query=task_description, limit=20, plan=qplan
        )
        cache_hits = 0
        cache_misses = 0
        fresh_files: list[dict[str, Any]] = []

        if self.settings.freshness_policy != "cached" and root_path.exists():
            root_resolved = root_path.resolve()
            checked_paths: dict[str, bool] = {}
            seen_hashes: set[str] = set()
            refreshed_any = False
            for fsum in fts_files:
                rel_path = fsum["relative_path"]
                fhash = fsum.get("file_hash") or ""
                if fhash and fhash in seen_hashes:
                    continue
                if rel_path in checked_paths:
                    is_fresh = checked_paths[rel_path]
                else:
                    is_fresh = self._is_summary_fresh(root_resolved, fsum)
                    checked_paths[rel_path] = is_fresh
                if is_fresh:
                    cache_hits += 1
                    if fhash:
                        seen_hashes.add(fhash)
                    fresh_files.append(fsum)
                else:
                    cache_misses += 1
                    status = self.indexer.sync_single_file(project_id, root_resolved, rel_path)
                    refreshed_any = True
                    if status in {"updated", "unchanged"}:
                        updated_row = self.file_repo.get_latest_summaries(project_id, file_ids=[fsum["file_id"]])
                        if updated_row:
                            item = dict(updated_row[0])
                            item["bm25_score"] = fsum.get("bm25_score", 0.0)
                            fresh_files.append(item)
            if refreshed_any and not fresh_files:
                fresh_files = self.fts.search_file_summaries(project_id=project_id, query=task_description, limit=20)
        else:
            cache_hits = len(fts_files)
            fresh_files = fts_files

        # 6. Search project memories (after any stale invalidation from step 4)
        fts_memories = self.fts.search_memories(
            project_id=project_id, query=task_description, limit=40, plan=qplan
        )
        core_memories: list[dict[str, Any]] = []
        for cat in ("Architecture", "Constraints", "Decisions"):
            core_memories.extend(self.memory_repo.list_by_project(project_id, category=cat, limit=3))

        fts_full_map = self.memory_repo.get_by_ids([m["id"] for m in fts_memories])
        mem_by_id: dict[str, dict[str, Any]] = {}
        for m in fts_memories:
            full = fts_full_map.get(m["id"])
            if full:
                full["bm25_score"] = m.get("bm25_score", 0.0)
                mem_by_id[m["id"]] = full
        for m in core_memories:
            if m["id"] not in mem_by_id:
                m["bm25_score"] = 2.0
                mem_by_id[m["id"]] = m

        # 7. Rank and deduplicate
        if len(fresh_files) < 2 and mem_by_id:
            mem_file_ids = [
                src["file_id"]
                for m in mem_by_id.values()
                for src in m.get("sources", [])
                if src.get("file_id")
            ]
            if mem_file_ids:
                existing_fids = {f["file_id"] for f in fresh_files}
                missing_fids = [fid for fid in dict.fromkeys(mem_file_ids) if fid not in existing_fids][:10]
                for row in self.file_repo.get_latest_summaries(project_id, file_ids=missing_fids):
                    item = dict(row)
                    item["bm25_score"] = -0.5
                    fresh_files.append(item)

        t_rank_start = time.perf_counter()
        include_hist = qplan.include_historical
        ranked_memories = self.ranking.rank_memories(
            list(mem_by_id.values()),
            query_identifiers=list(qplan.identifiers),
            include_historical=include_hist,
            task_intent=qplan.task_intent,
            ranking_mode=ranking_mode,
        )
        ranked_files = self.ranking.rank_file_summaries(
            fresh_files,
            query_identifiers=list(qplan.identifiers),
        )
        ranking_ms = round((time.perf_counter() - t_rank_start) * 1000.0, 2)

        # 8. Apply context budget with SHA-256 duplicate suppression & diagnostics
        t_asm_start = time.perf_counter()
        dup_map = self.file_repo.get_duplicate_paths_map(
            project_id, [f.get("file_hash", "") for f in ranked_files]
        )
        package = self.builder.build(
            ranked_memories=ranked_memories,
            ranked_files=ranked_files,
            context_budget=context_budget,
            include_categories=include_categories,
            duplicate_paths_map=dup_map,
        )
        assembly_ms = round((time.perf_counter() - t_asm_start) * 1000.0, 2)

        # 9. Record explicit token & performance analytics (O(1) SQL aggregates)
        total_indexed_tokens = self.file_repo.estimate_total_summary_tokens(
            project_id
        ) + self.memory_repo.estimate_total_memory_tokens(project_id)

        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        fts_ms = max(0.0, round(latency_ms - ranking_ms - assembly_ms, 2))
        retrieved_ids = [
            item["id"]
            for bucket in ("relevant_memories", "architecture_context", "constraints", "related_decisions")
            for item in package[bucket]
        ]
        selected_set = set(retrieved_ids)
        file_selected_ids = {f["file_id"] for f in package.get("relevant_file_summaries", []) if f.get("file_id")}
        candidate_total = len(ranked_memories) + len(ranked_files)
        selected_total = len(retrieved_ids) + len(file_selected_ids)
        excluded_total = max(0, candidate_total - selected_total)

        pipeline_stages = [
            {"stage": "1. Query normalization", "input_count": 1, "output_count": len(qplan.keywords) + len(qplan.identifiers), "excluded_count": 0},
            {"stage": "2. FTS5 & core retrieval", "input_count": candidate_total, "output_count": candidate_total, "excluded_count": 0, "duration_ms": fts_ms},
            {"stage": "3. Deterministic ranking", "input_count": candidate_total, "output_count": candidate_total, "excluded_count": 0, "duration_ms": ranking_ms},
            {"stage": "4. Budget selection & dedup", "input_count": candidate_total, "output_count": selected_total, "excluded_count": excluded_total, "duration_ms": assembly_ms},
        ]
        selected_items = [
            {
                "id": m["id"],
                "kind": "memory",
                "title": m["title"],
                "category": m["category"],
                "freshness": m["freshness"],
                "confidence": m["confidence"],
                "importance": m["importance"],
                "relevance_score": m.get("relevance_score", 0.0),
                "ranking_evidence": self.ranking.explain_memory_score(next((rm for rm in ranked_memories if rm["id"] == m["id"]), m)),
            }
            for bucket in ("architecture_context", "constraints", "related_decisions", "relevant_memories")
            for m in package[bucket]
        ] + [
            {
                "id": f.get("file_id", ""),
                "kind": "file",
                "title": f.get("relative_path", ""),
                "category": "FileSummary",
                "relevance_score": f.get("relevance_score", 0.0),
            }
            for f in package.get("relevant_file_summaries", [])
        ]
        excluded_items = [
            {
                "id": rm["id"],
                "kind": "memory",
                "title": rm["title"],
                "category": rm["category"],
                "relevance_score": rm.get("relevance_score", 0.0),
                "reason": "Exceeded memory budget or filtered by category/dedup",
            }
            for rm in ranked_memories
            if rm["id"] not in selected_set
        ][:30]

        retrieval_id = str(uuid.uuid4())
        if record_telemetry:
            self.analytics_repo.record_usage(
                project_id=project_id,
                retrieved_memory_ids=retrieved_ids,
                input_tokens_estimated=package["estimated_token_count"],
                baseline_tokens_estimated=total_indexed_tokens,
                total_indexed_tokens=total_indexed_tokens,
                actual_agent_input_tokens=actual_agent_input_tokens,
                source_tokens_read=source_tokens_read,
                latency_ms=latency_ms,
                cache_hits=cache_hits,
                cache_misses=cache_misses,
                session_id=session_id,
                agent_id=agent_id,
            )
            self._record_retrieval_event(
                retrieval_id=retrieval_id,
                project_id=project_id,
                agent_id=agent_id,
                session_id=session_id,
                task_id=task_id,
                query=task_description,
                normalized_query=" ".join([*qplan.identifiers, *qplan.keywords]),
                intent=qplan.intent,
                outcome="empty" if selected_total == 0 else "success",
                cache_status="hit" if (cache_hits > 0 and cache_misses == 0) else "miss",
                duration_ms=latency_ms,
                fts_ms=fts_ms,
                ranking_ms=ranking_ms,
                assembly_ms=assembly_ms,
                candidate_count=candidate_total,
                selected_count=selected_total,
                excluded_count=excluded_total,
                memory_count=len(retrieved_ids),
                file_count=len(file_selected_ids),
                duplicates_suppressed=int(package.get("duplicates_suppressed", 0)),
                context_budget=int(context_budget or self.settings.default_context_budget),
                estimated_tokens=int(package["estimated_token_count"]),
                measured_tokens=actual_agent_input_tokens,
                pipeline_stages=pipeline_stages,
                selected_items=selected_items,
                excluded_items=excluded_items,
                started_at=started_at,
            )

        package["retrieval_id"] = retrieval_id
        package["pipeline_stages"] = pipeline_stages
        package["selected_items_evidence"] = selected_items
        package["excluded_items_evidence"] = excluded_items

        package["project_id"] = project_id
        package["total_indexed_knowledge_tokens"] = total_indexed_tokens
        package["retrieved_context_tokens"] = package["estimated_token_count"]
        package["estimated_knowledge_reduction_tokens"] = max(
            0, total_indexed_tokens - package["estimated_token_count"]
        )
        package["context_retrieval_latency_ms"] = latency_ms
        total_checks = cache_hits + cache_misses
        package["cache_hit_rate"] = round(cache_hits / total_checks, 4) if total_checks > 0 else 1.0
        package["query_plan"] = {
            "intent": qplan.intent,
            "task_intent": qplan.task_intent,
            "preferred_categories": list(qplan.preferred_categories),
            "include_historical": qplan.include_historical,
            "strategy_explanation": qplan.strategy_explanation,
            "identifiers": list(qplan.identifiers),
            "keywords": list(qplan.keywords),
        }
        package["context_sufficiency"] = self.assess_context_sufficiency(
            project_id,
            task_description,
            package,
            context_budget=context_budget,
        )
        try:
            package["active_conflicts"] = self.memory_repo.fast_conflicts_for_memories(project_id, retrieved_ids)
        except Exception:
            package["active_conflicts"] = []
        self._record_exploration_signal(
            project_id=project_id,
            session_id=session_id,
            agent_id=None,
            task_id=None,
            event_kind="retrieval_before_task",
            source_kind="mcp_reported",
            target_path=None,
            sufficiency_status=package["context_sufficiency"]["status"],
            details={"intent": qplan.intent, "query": redact_query_preview(task_description)},
        )
        return package

    def prepare_context(
        self,
        project_id: str,
        task_description: str,
        intel_repo: Any,
        session_id: str | None = None,
        agent_id: str | None = None,
        context_budget: int | None = None,
    ) -> dict[str, Any]:
        """Proactively prepare and cache a dependency-fingerprinted context package."""
        if not self.project_repo.get_by_id(project_id):
            raise ValueError(f"Unknown project_id: {project_id}")

        from context_memory.core.ranking_engine import RANKING_VERSION

        budget = context_budget or self.settings.default_context_budget
        fp_key = hashlib.sha256(
            f"{project_id}|{task_description.strip().lower()}|{budget}|{self.settings.summary_config_hash}|{self.settings.freshness_policy}|{RANKING_VERSION}".encode(
                "utf-8"
            )
        ).hexdigest()[:16]

        cached = intel_repo.get_valid_cached_package(project_id, fp_key)
        if cached is not None:
            t_hit = time.perf_counter()
            dep_hashes = dict(cached["dependency_hashes"])
            mem_versions = dep_hashes.pop("_mem_versions", {})
            old_conflict_cnt = dep_hashes.pop("_conflict_count", None)
            still_valid = True
            for rel_path, old_hash in dep_hashes.items():
                frec = self.file_repo.get_by_relative_path(project_id, rel_path)
                if not frec or frec["status"] != "indexed" or frec["file_hash"] != old_hash:
                    still_valid = False
                    break
            if still_valid and isinstance(mem_versions, dict) and mem_versions:
                current_mems = self.memory_repo.get_updated_at_map(list(mem_versions.keys()))
                for mid, old_ts in mem_versions.items():
                    if current_mems.get(mid) != old_ts:
                        still_valid = False
                        break
            if still_valid and old_conflict_cnt is not None:
                cur_conflict_cnt = self.memory_repo.detect_conflicts(project_id).get("conflict_count", 0)
                if cur_conflict_cnt != old_conflict_cnt:
                    still_valid = False
            if still_valid:
                payload = dict(cached["package_payload"])
                payload["cache_status"] = "hit"
                payload["context_fingerprint"] = fp_key
                hit_ms = round((time.perf_counter() - t_hit) * 1000.0, 2)
                self._record_retrieval_event(
                    retrieval_id=str(uuid.uuid4()),
                    project_id=project_id,
                    agent_id=agent_id,
                    session_id=session_id,
                    task_id=None,
                    query=task_description,
                    normalized_query=task_description.strip().lower(),
                    intent="context_package_hit",
                    outcome="success",
                    cache_status="hit",
                    duration_ms=hit_ms,
                    fts_ms=0.0,
                    ranking_ms=0.0,
                    assembly_ms=hit_ms,
                    candidate_count=0,
                    selected_count=len(payload.get("relevant_file_summaries", [])) + len(payload.get("relevant_memories", [])),
                    excluded_count=0,
                    memory_count=len(payload.get("relevant_memories", [])),
                    file_count=len(payload.get("relevant_file_summaries", [])),
                    duplicates_suppressed=0,
                    context_budget=budget,
                    estimated_tokens=int(payload.get("estimated_token_count", 0)),
                    measured_tokens=None,
                    pipeline_stages=[{"stage": "1. Cache lookup", "input_count": 1, "output_count": 1, "excluded_count": 0, "duration_ms": hit_ms}],
                    selected_items=[],
                    excluded_items=[],
                    started_at=utc_now_iso(),
                )
                return payload

        pkg = self.retrieve(
            project_id=project_id,
            task_description=task_description,
            context_budget=budget,
            session_id=session_id,
        )
        dep_hashes: dict[str, Any] = {
            s["relative_path"]: s["file_hash"]
            for s in pkg.get("relevant_file_summaries", [])
            if s.get("relative_path") and s.get("file_hash")
        }
        mem_ids = [
            item["id"]
            for bucket in ("architecture_context", "constraints", "related_decisions", "relevant_memories")
            for item in pkg.get(bucket, [])
        ]
        if mem_ids:
            dep_hashes["_mem_versions"] = self.memory_repo.get_updated_at_map(mem_ids)
        dep_hashes["_conflict_count"] = len(pkg.get("active_conflicts") or [])
        intel_repo.store_prepared_package(
            project_id=project_id,
            fingerprint=fp_key,
            task_description=task_description,
            dependency_hashes=dep_hashes,
            payload=pkg,
            estimated_tokens=pkg["estimated_token_count"],
            session_id=session_id,
            agent_id=agent_id,
        )
        pkg["cache_status"] = "miss_prepared"
        pkg["context_fingerprint"] = fp_key
        if "context_sufficiency" not in pkg:
            pkg["context_sufficiency"] = self.assess_context_sufficiency(
                project_id,
                task_description,
                pkg,
                context_budget=budget,
            )
        self._record_exploration_signal(
            project_id=project_id,
            session_id=session_id,
            agent_id=agent_id,
            task_id=None,
            event_kind="context_prepared",
            source_kind="mcp_reported",
            target_path=None,
            sufficiency_status=pkg["context_sufficiency"]["status"],
            details={"cache_status": pkg["cache_status"], "fingerprint": fp_key},
        )
        return pkg

    def _is_summary_fresh(self, root_path: Path, fsum: dict[str, Any]) -> bool:
        """Verify file exists, current SHA-256 matches indexed hash, and config hash matches."""
        candidate = (root_path / fsum["relative_path"]).resolve()
        if not candidate.is_relative_to(root_path.resolve()) or not candidate.is_file():
            return False

        stored_cfg = fsum.get("config_hash", "")
        if stored_cfg and stored_cfg != self.settings.summary_config_hash:
            return False

        try:
            current_hash = hashlib.sha256(candidate.read_bytes()).hexdigest()
        except OSError:
            return False

        expected_hash = fsum.get("source_hash") or fsum.get("file_hash")
        return current_hash == expected_hash

    def explain(self, memory_id: str) -> dict[str, Any]:
        """Explain why a memory entry exists, its sources, relevance signals, and freshness."""
        mem = self.memory_repo.get_by_id(memory_id)
        if not mem:
            raise ValueError(f"Unknown memory_id: {memory_id}")

        score = self.ranking.score_memory(mem)
        return {
            "memory_id": mem["id"],
            "project_id": mem["project_id"],
            "category": mem["category"],
            "title": mem["title"],
            "content_integrity": mem.get("content_integrity", "missing"),
            "content_hash": mem.get("content_hash", ""),
            "provenance_status": mem.get("provenance_status", "unverified"),
            "source_verification": mem.get("source_verification", []),
            "retrieval_reason": (
                f"Category '{mem['category']}' with importance {mem['importance']}/5, "
                f"confidence {mem['confidence']:.2f}, freshness '{mem['freshness']}', "
                f"integrity '{mem.get('content_integrity', 'missing')}', "
                f"and provenance '{mem.get('provenance_status', 'unverified')}'."
            ),
            "source_information": {
                "source_type": mem["source_type"],
                "provenance_status": mem.get("provenance_status", "unverified"),
                "sources": mem.get("sources", []),
                "created_at": mem["created_at"],
                "updated_at": mem["updated_at"],
            },
            "relevance_information": {
                "base_score": score,
                "importance": mem["importance"],
                "confidence": mem["confidence"],
                "feedback_count": len(mem.get("feedback", [])),
            },
            "freshness_status": mem["freshness"],
        }

    def _record_retrieval_event(
        self,
        *,
        retrieval_id: str,
        project_id: str,
        agent_id: str | None,
        session_id: str | None,
        task_id: str | None,
        query: str,
        normalized_query: str,
        intent: str,
        outcome: str,
        cache_status: str,
        duration_ms: float,
        fts_ms: float,
        ranking_ms: float,
        assembly_ms: float,
        candidate_count: int,
        selected_count: int,
        excluded_count: int,
        memory_count: int,
        file_count: int,
        duplicates_suppressed: int,
        context_budget: int,
        estimated_tokens: int,
        measured_tokens: int | None,
        pipeline_stages: list[dict[str, Any]],
        selected_items: list[dict[str, Any]],
        excluded_items: list[dict[str, Any]],
        started_at: str,
    ) -> None:
        import json

        q_clean = redact_query_preview(query)
        q_fp = hashlib.sha256(f"{project_id}|{query.strip().lower()}".encode("utf-8")).hexdigest()[:16]
        now = utc_now_iso()
        try:
            with self.analytics_repo.db.transaction() as conn:
                conn.execute(
                    """
                    INSERT INTO retrieval_events (
                        id, project_id, agent_id, session_id, task_id,
                        query_fingerprint, query_preview, normalized_query, intent,
                        outcome, cache_status, duration_ms, fts_ms, ranking_ms, assembly_ms,
                        candidate_count, selected_count, excluded_count, memory_count, file_count,
                        duplicates_suppressed, context_budget, estimated_tokens, measured_tokens,
                        pipeline_stages_json, selected_items_json, excluded_items_json,
                        started_at, completed_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        retrieval_id,
                        project_id,
                        agent_id,
                        session_id,
                        task_id,
                        q_fp,
                        q_clean,
                        normalized_query[:240],
                        intent,
                        outcome,
                        cache_status,
                        duration_ms,
                        fts_ms,
                        ranking_ms,
                        assembly_ms,
                        candidate_count,
                        selected_count,
                        excluded_count,
                        memory_count,
                        file_count,
                        duplicates_suppressed,
                        context_budget,
                        estimated_tokens,
                        measured_tokens,
                        json.dumps(pipeline_stages),
                        json.dumps(selected_items),
                        json.dumps(excluded_items),
                        started_at,
                        now,
                    ),
                )
        except Exception:
            pass

    def assess_context_sufficiency(
        self,
        project_id: str,
        task_description: str,
        package: dict[str, Any],
        *,
        context_budget: int | None = None,
    ) -> dict[str, Any]:
        """Deterministic assessment of retrieved context sufficiency and evidence validity."""
        proj = self.project_repo.get_by_id(project_id)
        root_path = Path(proj["root_path"]) if proj else None
        qplan = analyze_query(task_description)
        budget = context_budget or self.settings.default_context_budget
        est_tokens = int(package.get("estimated_token_count", 0))

        arch_items = list(package.get("architecture_context") or [])
        decision_items = list(package.get("related_decisions") or [])
        constraint_items = list(package.get("constraints") or [])
        mem_items = list(package.get("relevant_memories") or [])
        file_items = list(package.get("relevant_file_summaries") or [])
        all_mems = arch_items + decision_items + constraint_items + mem_items

        stale_memories = [
            m.get("title", m.get("id", ""))
            for m in all_mems
            if m.get("freshness", "current") != "current"
            or m.get("provenance_status") in ("superseded", "conflicting", "stale_evidence", "outdated", "stale", "missing")
        ]
        integrity_mismatches = [
            m.get("title", m.get("id", ""))
            for m in all_mems
            if m.get("content_integrity") == "mismatch"
        ]

        stale_files: list[str] = []
        valid_hashes = 0
        checked_hashes = 0
        for fsum in file_items:
            rel = fsum.get("relative_path")
            if not rel:
                continue
            checked_hashes += 1
            if root_path is not None and not self._is_summary_fresh(root_path, fsum):
                stale_files.append(rel)
            else:
                valid_hashes += 1

        # Also check memory source hashes against current files table
        for m in all_mems:
            for src in m.get("sources") or []:
                rel = src.get("relative_path")
                sh = src.get("source_hash")
                if rel and sh:
                    checked_hashes += 1
                    frec = self.file_repo.get_by_relative_path(project_id, rel)
                    if not frec or frec.get("status") != "indexed" or frec.get("file_hash") != sh:
                        if rel not in stale_files:
                            stale_files.append(rel)
                    else:
                        valid_hashes += 1

        # Query relevance across retrieved items
        terms = [t.lower() for t in (*qplan.identifiers, *qplan.keywords) if len(t) >= 2]
        hay_parts = [
            f"{m.get('title', '')} {m.get('content', '')}".lower() for m in all_mems
        ] + [
            f"{f.get('relative_path', '')} {f.get('summary', '')}".lower() for f in file_items
        ]
        combined_hay = "\n".join(hay_parts)
        matched_terms = [t for t in terms if t in combined_hay] if terms else []
        query_relevance = round(len(matched_terms) / len(terms), 3) if terms else (1.0 if (all_mems or file_items) else 0.0)

        # Identifier coverage
        unindexed_identifiers = [
            ident for ident in qplan.identifiers
            if ident.lower() not in combined_hay
        ]

        missing_evidence: list[str] = []
        if not all_mems and not file_items:
            missing_evidence.append("empty_retrieval")
        if not arch_items:
            missing_evidence.append("no_architecture_context")
        if stale_files or stale_memories:
            missing_evidence.append("stale_or_invalidated_evidence")
        if integrity_mismatches:
            missing_evidence.append("content_integrity_mismatch")
        if unindexed_identifiers:
            missing_evidence.append("unmatched_query_identifiers")
        if not file_items and not mem_items:
            missing_evidence.append("no_implementation_coverage")
        truncated = est_tokens >= int(budget * 0.95) and budget > 0
        if truncated:
            missing_evidence.append("context_budget_near_limit")

        has_stale = bool(stale_files or stale_memories or integrity_mismatches)
        if has_stale:
            status = "stale_evidence"
        elif (not all_mems and not file_items) or (terms and query_relevance < 0.25):
            status = "insufficient"
        elif missing_evidence:
            status = "partially_sufficient"
        else:
            status = "sufficient"

        total_items = len(all_mems) + len(file_items)
        fresh_items = total_items - len(stale_memories) - len(stale_files)
        return {
            "status": status,
            "query_relevance": query_relevance,
            "evidence_freshness": {
                "total_items": total_items,
                "fresh_items": max(0, fresh_items),
                "stale_memories": stale_memories,
                "stale_files": stale_files,
                "integrity_mismatches": integrity_mismatches,
            },
            "source_hash_validity": {
                "checked": checked_hashes,
                "valid": valid_hashes,
                "invalid": len(stale_files),
            },
            "architecture_coverage": len(arch_items) > 0,
            "relevant_decisions": len(decision_items),
            "implementation_coverage": len(file_items) + len(mem_items),
            "missing_evidence": missing_evidence,
            "unmatched_identifiers": unindexed_identifiers,
            "context_budget": {
                "budget": budget,
                "estimated_tokens": est_tokens,
                "utilization_ratio": round(est_tokens / budget, 3) if budget > 0 else 0.0,
                "truncated": truncated,
            },
        }

    def _record_exploration_signal(
        self,
        *,
        project_id: str,
        session_id: str | None,
        agent_id: str | None,
        task_id: str | None,
        event_kind: str,
        source_kind: str,
        target_path: str | None,
        sufficiency_status: str | None,
        details: dict[str, Any] | None = None,
    ) -> None:
        import json

        try:
            with self.analytics_repo.db.transaction() as conn:
                conn.execute(
                    """
                    INSERT INTO exploration_telemetry (
                        id, project_id, session_id, agent_id, task_id,
                        event_kind, source_kind, target_path, already_indexed_valid,
                        sufficiency_status, details_json, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(uuid.uuid4()),
                        project_id,
                        session_id,
                        agent_id,
                        task_id,
                        event_kind,
                        source_kind,
                        target_path,
                        0,
                        sufficiency_status,
                        json.dumps(details or {}),
                        utc_now_iso(),
                    ),
                )
        except Exception:
            pass
