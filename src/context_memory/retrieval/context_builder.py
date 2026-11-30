"""Context package assembly with SHA-256 deduplication, token budgeting, and diagnostics."""

from __future__ import annotations

from typing import Any

from context_memory.config.settings import Settings
from context_memory.core.ranking_engine import estimate_tokens


class ContextBuilder:
    """Builds a compact, deduplicated, budgeted, explainable context package."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def build(
        self,
        ranked_memories: list[dict[str, Any]],
        ranked_files: list[dict[str, Any]],
        context_budget: int | None = None,
        include_categories: list[str] | None = None,
        duplicate_paths_map: dict[str, list[str]] | None = None,
    ) -> dict[str, Any]:
        budget = max(100, context_budget or self.settings.default_context_budget)
        allowed_cats = {c.lower() for c in include_categories} if include_categories else None
        dup_map = duplicate_paths_map or {}

        used_tokens = 0
        seen_memory_ids: set[str] = set()
        seen_memory_hashes: dict[str, str] = {}
        seen_norm_texts: dict[str, str] = {}
        seen_file_ids: set[str] = set()
        seen_file_hashes: set[str] = set()
        duplicates_suppressed = 0
        grouped_duplicates: list[dict[str, Any]] = []

        architecture_context: list[dict[str, Any]] = []
        constraints: list[dict[str, Any]] = []
        related_decisions: list[dict[str, Any]] = []
        relevant_memories: list[dict[str, Any]] = []
        relevant_file_summaries: list[dict[str, Any]] = []
        source_references: list[dict[str, Any]] = []
        retrieval_diagnostics: list[dict[str, Any]] = []

        file_budget = int(budget * 0.35)
        memory_budget = budget - file_budget
        per_cat_soft_cap = max(250, int(memory_budget * 0.5))

        mem_tokens = 0
        cat_tokens: dict[str, int] = {}
        deferred: list[tuple[dict[str, Any], int]] = []
        excluded_evidence: list[dict[str, Any]] = []
        critical_evidence_omitted = False

        def _accept_memory(mem: dict[str, Any], cost: int) -> None:
            nonlocal mem_tokens, used_tokens
            mid = mem["id"]
            chash = mem.get("content_hash") or ""
            cat = str(mem["category"]).lower()
            seen_memory_ids.add(mid)
            if chash:
                seen_memory_hashes[chash] = mid
            norm_key = " ".join(f"{mem['title']} {mem['content']}".lower().split())
            seen_norm_texts[norm_key] = mid
            mem_tokens += cost
            used_tokens += cost
            cat_tokens[cat] = cat_tokens.get(cat, 0) + cost

            compact = {
                "id": mid,
                "category": mem["category"],
                "title": mem["title"],
                "content": mem["content"],
                "content_hash": chash,
                "content_integrity": mem.get("content_integrity", "missing"),
                "source_type": mem.get("source_type", "agent"),
                "freshness": mem["freshness"],
                "provenance_status": mem.get("provenance_status", "unverified"),
                "source_verification": mem.get("source_verification", []),
                "confidence": mem["confidence"],
                "importance": mem["importance"],
                "relevance_score": mem.get("relevance_score", 0.0),
            }

            if cat == "architecture":
                architecture_context.append(compact)
            elif cat == "constraints":
                constraints.append(compact)
            elif cat == "decisions":
                related_decisions.append(compact)
            else:
                relevant_memories.append(compact)

            provenance_paths: list[str] = []
            for src in mem.get("sources", []):
                rpath = src.get("relative_path") or ""
                if rpath:
                    provenance_paths.append(rpath)
                source_references.append(
                    {
                        "memory_id": mid,
                        "relative_path": rpath,
                        "source_location": src.get("source_location") or "",
                        "source_hash": src.get("source_hash") or "",
                    }
                )

            retrieval_diagnostics.append(
                {
                    "item_id": mid,
                    "title": mem["title"],
                    "source_type": "extracted_knowledge" if mem.get("source_type") == "extracted" else "saved_memory",
                    "relevance_score": mem.get("relevance_score", 0.0),
                    "freshness": mem["freshness"],
                    "provenance_status": mem.get("provenance_status", "unverified"),
                    "content_integrity": mem.get("content_integrity", "missing"),
                    "duplicate_suppressed": False,
                    "provenance": provenance_paths,
                    "retrieval_reason": (
                        f"Matched {mem['category']} entry with score {mem.get('relevance_score', 0.0):.2f} "
                        f"and provenance '{mem.get('provenance_status', 'unverified')}'."
                    ),
                }
            )

        # Pass 1: diversity-aware selection within per-category soft cap
        for mem in ranked_memories:
            mid = mem["id"]
            if mid in seen_memory_ids:
                continue
            chash = mem.get("content_hash") or ""
            norm_key = " ".join(f"{mem['title']} {mem['content']}".lower().split())
            if chash and chash in seen_memory_hashes:
                duplicates_suppressed += 1
                primary_id = seen_memory_hashes[chash]
                grouped_duplicates.append({"duplicate_id": mid, "grouped_under_id": primary_id, "reason": "duplicate_content_hash"})
                excluded_evidence.append({"id": mid, "title": mem["title"], "category": mem["category"], "reason": "duplicate_content_hash"})
                continue
            if norm_key in seen_norm_texts:
                duplicates_suppressed += 1
                primary_id = seen_norm_texts[norm_key]
                grouped_duplicates.append({"duplicate_id": mid, "grouped_under_id": primary_id, "reason": "normalized_content_duplicate"})
                excluded_evidence.append({"id": mid, "title": mem["title"], "category": mem["category"], "reason": "normalized_content_duplicate"})
                continue

            cat = str(mem["category"]).lower()
            if allowed_cats is not None and cat not in allowed_cats:
                continue

            entry_text = f"{mem['title']}: {mem['content']}"
            cost = estimate_tokens(entry_text)
            if (
                cat_tokens.get(cat, 0) + cost > per_cat_soft_cap
                and cat_tokens.get(cat, 0) > 0
            ):
                deferred.append((mem, cost))
                continue
            if (
                mem_tokens + cost > memory_budget
                and (relevant_memories or architecture_context or constraints or related_decisions)
            ):
                deferred.append((mem, cost))
                continue
            _accept_memory(mem, cost)

        # Pass 2: fill remaining memory_budget with deferred items by relevance
        for mem, cost in deferred:
            mid = mem["id"]
            if mid in seen_memory_ids:
                continue
            if mem_tokens + cost <= memory_budget:
                _accept_memory(mem, cost)
            else:
                is_crit = int(mem.get("importance", 3)) >= 4 or str(mem.get("category", "")).lower() in ("architecture", "decisions", "constraints")
                if is_crit:
                    critical_evidence_omitted = True
                excluded_evidence.append(
                    {
                        "id": mid,
                        "title": mem["title"],
                        "category": mem["category"],
                        "critical": is_crit,
                        "reason": "memory_budget_exceeded",
                    }
                )

        file_tokens = 0
        remaining_total = max(0, budget - used_tokens)
        effective_file_budget = max(file_budget, remaining_total)

        for fsum in ranked_files:
            fid = fsum["file_id"]
            fhash = fsum.get("file_hash") or ""
            if fid in seen_file_ids:
                continue
            if fhash and fhash in seen_file_hashes:
                duplicates_suppressed += 1
                continue

            cost = estimate_tokens(fsum["summary"])
            if file_tokens + cost > effective_file_budget and relevant_file_summaries:
                excluded_evidence.append(
                    {
                        "id": fid,
                        "title": fsum["relative_path"],
                        "category": "FileSummary",
                        "critical": False,
                        "reason": "file_budget_exceeded",
                    }
                )
                continue

            seen_file_ids.add(fid)
            if fhash:
                seen_file_hashes.add(fhash)
            file_tokens += cost
            used_tokens += cost

            all_paths = dup_map.get(fhash, [fsum["relative_path"]])
            other_paths = [p for p in all_paths if p != fsum["relative_path"]]

            relevant_file_summaries.append(
                {
                    "file_id": fid,
                    "relative_path": fsum["relative_path"],
                    "language": fsum["language"],
                    "summary": fsum["summary"],
                    "file_hash": fhash,
                    "duplicate_paths": other_paths,
                    "relevance_score": fsum.get("relevance_score", 0.0),
                }
            )
            source_references.append(
                {
                    "file_id": fid,
                    "relative_path": fsum["relative_path"],
                    "source_hash": fhash,
                    "duplicate_paths": other_paths,
                }
            )
            retrieval_diagnostics.append(
                {
                    "item_id": fid,
                    "title": fsum["relative_path"],
                    "source_type": "file_summary",
                    "relevance_score": fsum.get("relevance_score", 0.0),
                    "freshness": "current",
                    "duplicate_suppressed": bool(other_paths),
                    "provenance": [fsum["relative_path"], *other_paths],
                    "retrieval_reason": (
                        f"Matched file summary for {fsum['relative_path']} "
                        f"(score {fsum.get('relevance_score', 0.0)})"
                        + (f"; suppressed {len(other_paths)} identical-hash copy(s)." if other_paths else ".")
                    ),
                }
            )

        return {
            "relevant_memories": relevant_memories,
            "relevant_file_summaries": relevant_file_summaries,
            "architecture_context": architecture_context,
            "constraints": constraints,
            "related_decisions": related_decisions,
            "source_references": source_references,
            "retrieval_diagnostics": retrieval_diagnostics,
            "excluded_evidence": excluded_evidence,
            "grouped_duplicates": grouped_duplicates,
            "assembly_diagnostics": {
                "budget": budget,
                "memory_budget": memory_budget,
                "file_budget": effective_file_budget,
                "used_tokens_estimate": used_tokens,
                "utilization_ratio": round(used_tokens / budget, 3) if budget > 0 else 0.0,
                "truncated": len(excluded_evidence) > 0,
                "excluded_count": len(excluded_evidence),
                "critical_evidence_omitted": critical_evidence_omitted,
                "category_token_distribution": cat_tokens,
                "token_measurement_status": "estimated_only",
            },
            "duplicates_suppressed": duplicates_suppressed,
            "estimated_token_count": used_tokens,
            "context_budget": budget,
        }
