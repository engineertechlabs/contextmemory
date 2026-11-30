"""Dashboard service for Milestone 7.7 Consistency & Project Health Explorer."""

from __future__ import annotations

from typing import Any

from context_memory.app import ContextMemoryApp
from context_memory.dashboard.services.project_service import ProjectNotFoundError
from context_memory.storage.repositories.consistency_explorer import (
    ConsistencyExplorerRepository,
    InvalidWarningTransitionError,
)
from context_memory.storage.repositories.intelligence import IntelligenceRepository


class ConsistencyWarningNotFoundError(Exception):
    """Raised when a consistency warning does not exist in the project."""


class ConsistencyDashboardService:
    """Orchestrates consistency checks, warning lifecycle, health assessment, and trends."""

    def __init__(self, cm_app: ContextMemoryApp) -> None:
        self.cm = cm_app
        self.repo = ConsistencyExplorerRepository(cm_app.db)
        self.intel_repo = IntelligenceRepository(cm_app.db)

    def _require_project(self, project_id: str) -> None:
        if not self.cm.project_repo.get_by_id(project_id):
            raise ProjectNotFoundError(f"Unknown project_id: {project_id}")

    def list_warnings(
        self,
        project_id: str,
        *,
        severity: str | None = None,
        warning_type: str | None = None,
        status: str | None = None,
        search: str | None = None,
        sort_by: str = "severity",
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        self._require_project(project_id)
        return self.repo.list_warnings(
            project_id,
            severity=severity,
            warning_type=warning_type,
            status=status,
            search=search,
            sort_by=sort_by,
            limit=max(1, min(limit, 200)),
            offset=max(0, offset),
        )

    def get_statistics(self, project_id: str) -> dict[str, Any]:
        self._require_project(project_id)
        return self.repo.get_statistics(project_id)

    def _classify_health(self, stats: dict[str, Any]) -> tuple[str, str, list[str], list[str]]:
        detected: list[str] = []
        inferred: list[str] = []
        if stats["critical_warnings"] > 0:
            detected.append(f"{stats['critical_warnings']} critical consistency warning(s)")
        if stats["broken_dependencies"] > 0:
            detected.append(f"{stats['broken_dependencies']} broken internal dependency warning(s)")
        if stats["outdated_checkpoints"] > 0:
            detected.append(f"{stats['outdated_checkpoints']} outdated task checkpoint(s)")
        if stats["documentation_code_drift"] > 0:
            detected.append(f"{stats['documentation_code_drift']} documentation-code drift warning(s)")
        if stats["conflicting_decisions"] > 0:
            detected.append(f"{stats['conflicting_decisions']} conflicting decision warning(s)")
        if stats["stale_knowledge"] > 0:
            inferred.append(f"{stats['stale_knowledge']} stale knowledge entry(ies) pending refresh")
        if stats["unverified_evidence"] > 0:
            inferred.append(f"{stats['unverified_evidence']} unverified evidence item(s)")
        if stats["external_unresolved_imports"] > 0:
            inferred.append(f"{stats['external_unresolved_imports']} external/unresolved import(s) (non-defect unless internal)")

        if stats["critical_warnings"] > 0 or stats["broken_dependencies"] > 0:
            status = "degraded"
            explanation = "Project has broken internal dependencies or critical consistency warnings requiring attention."
        elif (
            stats["active_warnings"] > 0
            or stats["stale_knowledge"] > 0
            or stats["outdated_checkpoints"] > 0
            or stats["conflicting_decisions"] > 0
            or stats["documentation_code_drift"] > 0
        ):
            status = "attention_needed"
            explanation = "Project has active warnings, stale knowledge, or conflicting decisions to review."
        else:
            status = "healthy"
            explanation = "No active consistency warnings, broken internal dependencies, or stale knowledge detected."
        return status, explanation, detected, inferred

    def get_health(self, project_id: str) -> dict[str, Any]:
        self._require_project(project_id)
        stats = self.repo.get_statistics(project_id)
        status, explanation, detected, inferred = self._classify_health(stats)
        history = self.repo.list_health_history(project_id, limit=2, offset=0)["items"]
        return {
            "project_id": project_id,
            "health_status": status,
            "explanation": explanation,
            "detected_issues": detected,
            "inferred_risks": inferred,
            "statistics": stats,
            "assessed_at": history[0]["created_at"] if history else None,
            "previous_assessment": history[1] if len(history) > 1 else (history[0] if history else None),
        }

    def assess_health(self, project_id: str) -> dict[str, Any]:
        self._require_project(project_id)
        prev_warnings = {
            w["warning_key"]: w["status"]
            for w in self.intel_repo.list_consistency_warnings(project_id, active_only=False)
            if w.get("warning_key")
        }
        self.cm.consistency.run_consistency_check(project_id)
        after_warnings = self.intel_repo.list_consistency_warnings(project_id, active_only=False)

        newly_detected = 0
        resolved_count = 0
        reopened_count = 0
        for w in after_warnings:
            k = w.get("warning_key") or ""
            prev_st = prev_warnings.get(k)
            cur_st = w.get("status")
            if prev_st is None:
                newly_detected += 1
            elif prev_st != "resolved" and cur_st == "resolved":
                resolved_count += 1
            elif prev_st == "resolved" and cur_st == "reopened":
                reopened_count += 1

        stats = self.repo.get_statistics(project_id)
        status, explanation, detected, inferred = self._classify_health(stats)
        snapshot = self.repo.record_health_assessment(
            project_id,
            health_status=status,
            explanation=explanation,
            stats=stats,
            newly_detected=newly_detected,
            resolved_count=resolved_count,
            reopened_count=reopened_count,
        )
        self.intel_repo.record_timeline_event(
            project_id=project_id,
            event_type="health_assessed",
            title=f"Health assessment: {status} ({stats['active_warnings']} active warning(s))",
            entity_id=snapshot["id"],
            details={"health_status": status, "newly_detected": newly_detected, "resolved_count": resolved_count, "reopened_count": reopened_count},
        )
        history = self.repo.list_health_history(project_id, limit=2, offset=0)["items"]
        return {
            "project_id": project_id,
            "health_status": status,
            "explanation": explanation,
            "detected_issues": detected,
            "inferred_risks": inferred,
            "statistics": stats,
            "assessed_at": snapshot["created_at"],
            "previous_assessment": history[1] if len(history) > 1 else None,
        }

    def get_health_history(self, project_id: str, *, limit: int = 30, offset: int = 0) -> dict[str, Any]:
        self._require_project(project_id)
        return self.repo.list_health_history(project_id, limit=max(1, min(limit, 100)), offset=max(0, offset))

    def get_warning_detail(self, project_id: str, warning_id: str) -> dict[str, Any]:
        self._require_project(project_id)
        w = self.repo.get_warning(project_id, warning_id)
        if not w:
            raise ConsistencyWarningNotFoundError(f"Warning '{warning_id}' not found in project '{project_id}'")
        return w

    def get_warning_related(self, project_id: str, warning_id: str) -> dict[str, Any]:
        w = self.get_warning_detail(project_id, warning_id)
        return self.repo.get_warning_related_entities(project_id, w)

    def transition_warning(self, project_id: str, warning_id: str, target_status: str, note: str = "") -> dict[str, Any]:
        self._require_project(project_id)
        try:
            updated = self.repo.transition_warning(project_id, warning_id, target_status, note=note)
        except InvalidWarningTransitionError as exc:
            raise ValueError(str(exc)) from exc
        if not updated:
            raise ConsistencyWarningNotFoundError(f"Warning '{warning_id}' not found in project '{project_id}'")

        self.intel_repo.record_timeline_event(
            project_id=project_id,
            event_type=f"warning_{target_status}",
            title=f"Warning {target_status}: {updated['description'][:70]}",
            entity_id=warning_id,
            details={"provenance_origin": "user_initiated", "status": target_status, "note": note.strip()},
        )
        return updated

    def get_recent_changes(self, project_id: str, *, limit: int = 30) -> dict[str, Any]:
        self._require_project(project_id)
        changes = self.intel_repo.list_change_events(project_id, limit=max(1, min(limit, 100)))
        events = self.intel_repo.list_timeline(project_id, limit=max(1, min(limit, 100)))
        consistency_events = [
            e
            for e in events
            if e.get("event_type", "").startswith(("warning_", "health_"))
        ]
        return {
            "project_id": project_id,
            "change_events": changes,
            "consistency_events": consistency_events,
        }

    def list_knowledge_consistency(self, project_id: str, *, limit: int = 50, offset: int = 0) -> dict[str, Any]:
        self._require_project(project_id)
        return self.repo.list_knowledge_consistency(project_id, limit=max(1, min(limit, 200)), offset=max(0, offset))
