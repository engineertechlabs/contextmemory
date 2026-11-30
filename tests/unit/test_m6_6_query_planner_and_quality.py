"""Milestone 6.6 tests: query planner, identifier prioritization, Precision@5, Recall@10, MRR."""

from __future__ import annotations

from pathlib import Path

from context_memory.app import ContextMemoryApp
from context_memory.retrieval.query_planner import analyze_query


def test_query_planner_classification() -> None:
    p1 = analyze_query("Handler0 auth tokens")
    assert p1.intent == "mixed"
    assert p1.identifiers == ("Handler0",)
    assert "auth" in p1.keywords and "tokens" in p1.keywords

    p2 = analyze_query("How does authentication work?")
    assert p2.intent == "natural_language"
    assert "how" not in [k.lower() for k in p2.tokens]
    assert "does" not in [k.lower() for k in p2.tokens]

    p3 = analyze_query("database project_id constraints")
    assert p3.intent == "mixed"
    assert "project_id" in p3.identifiers


def test_identifier_mixed_with_common_terms_not_drowned_by_markdown(tmp_path: Path) -> None:
    proj = tmp_path / "m66_qual"
    proj.mkdir()
    (proj / "docs").mkdir()
    (proj / "src").mkdir()

    # 200 generic Markdown docs containing "auth" and "tokens"
    for i in range(200):
        (proj / "docs" / f"note_{i:03d}.md").write_text(
            f"# Guide {i}\n\nGeneral auth and tokens documentation.\n",
            encoding="utf-8",
        )

    # Target code file with rare identifier Handler0 + authService.ts
    (proj / "src" / "svc0.py").write_text(
        '"""Service 0."""\nclass Handler0:\n    def handle(self):\n        return True\n',
        encoding="utf-8",
    )
    (proj / "src" / "authService.ts").write_text(
        "export function verifyJwtToken(token: string) { return Boolean(token); }\n",
        encoding="utf-8",
    )

    cm = ContextMemoryApp.create(db_path=tmp_path / "m66.db")
    pid = cm.projects.initialize(str(proj))["project_id"]

    queries_and_expected = [
        ("Handler0 auth tokens", "src/svc0.py"),
        ("verifyJwtToken authService", "src/authService.ts"),
    ]
    reciprocal_ranks: list[float] = []
    precision_at_5_scores: list[float] = []
    recall_at_10_scores: list[float] = []

    for query, expected_path in queries_and_expected:
        pkg = cm.context.retrieve(pid, query)
        paths = [f["relative_path"] for f in pkg["relevant_file_summaries"]]
        assert expected_path in paths[:5], f"{expected_path} missing from top 5 for '{query}': {paths}"
        rank_idx = paths.index(expected_path) + 1
        reciprocal_ranks.append(1.0 / rank_idx)
        precision_at_5_scores.append(1.0 if expected_path in paths[:5] else 0.0)
        recall_at_10_scores.append(1.0 if expected_path in paths[:10] else 0.0)

    mrr = sum(reciprocal_ranks) / len(reciprocal_ranks)
    assert mrr == 1.0
    assert min(precision_at_5_scores) == 1.0
    assert min(recall_at_10_scores) == 1.0
    cm.shutdown()
