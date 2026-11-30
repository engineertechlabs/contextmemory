"""Incremental file indexer with single-read hashing and deterministic summarization."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from context_memory.config.settings import Settings
from context_memory.indexing.extractor import KnowledgeExtractor
from context_memory.indexing.fingerprint import detect_language
from context_memory.indexing.parsers import default_parser_registry
from context_memory.indexing.parsers.frameworks import apply_framework_adapters
from context_memory.indexing.scanner import ProjectScanner
from context_memory.indexing.summarizer import summarize_content
from context_memory.indexing.technology_detector import TechnologyDetector
from context_memory.storage.repositories.files import FileRepository
from context_memory.storage.repositories.memories import MemoryRepository


@dataclass
class SyncStats:
    """Result counts from an incremental project sync."""

    changed_files: list[str]
    unchanged_files: list[str]
    removed_files: list[str]
    updated_summaries: int
    stale_memories_marked: int


class FileIndexer:
    """Indexes project files incrementally using single-read SHA-256 fingerprints."""

    def __init__(
        self,
        settings: Settings,
        scanner: ProjectScanner,
        file_repo: FileRepository,
        memory_repo: MemoryRepository,
        invalidation_engine: Any | None = None,
    ) -> None:
        self.settings = settings
        self.scanner = scanner
        self.file_repo = file_repo
        self.memory_repo = memory_repo
        self.extractor = KnowledgeExtractor()
        self.invalidation_engine = invalidation_engine
        self.tech_detector = TechnologyDetector()
        self.parser_registry = default_parser_registry()

    def sync_project(
        self,
        project_id: str,
        root_path: Path,
        force: bool = False,
        verify_hashes: bool = True,
        verification_mode: str = "full",
    ) -> SyncStats:
        """Scan project directory and incrementally index changed/new/deleted files."""
        if verification_mode in {"incremental", "metadata_only"}:
            verify_hashes = False
        root = root_path.resolve()
        discovered = self.scanner.scan_with_metadata(root)
        existing_records = {
            r["relative_path"]: r
            for r in self.file_repo.get_by_project(project_id, include_deleted=False)
        }
        known_files_map: dict[str, str] = {
            rel: r["id"] for rel, r in existing_records.items()
        }
        known_paths: set[str] = set(known_files_map.keys())
        is_bulk_init = len(existing_records) == 0 and len(discovered) > 10

        changed_files: list[str] = []
        unchanged_files: list[str] = []
        removed_files: list[str] = []
        updated_summaries = 0
        stale_memories_marked = 0
        seen_paths: set[str] = set()
        parsed_queue: list[tuple[str, str, str, str, str]] = []

        with self.file_repo.db.transaction():
            for scanned in discovered:
                file_path = scanned.path
                rel_path = scanned.relative_path
                seen_paths.add(rel_path)

                modified_at = datetime.fromtimestamp(scanned.mtime, tz=timezone.utc).isoformat()
                existing = existing_records.get(rel_path)

                # Fast preliminary check: size + mtime match when full hash verification isn't requested
                if (
                    not force
                    and not verify_hashes
                    and existing is not None
                    and int(existing["file_size"]) == scanned.size
                    and existing["modified_at"] == modified_at
                ):
                    unchanged_files.append(rel_path)
                    continue

                try:
                    raw_bytes = file_path.read_bytes()
                except OSError:
                    continue

                if b"\x00" in raw_bytes[:4096]:
                    continue

                file_hash = hashlib.sha256(raw_bytes).hexdigest()
                if not force and existing is not None and existing["file_hash"] == file_hash:
                    unchanged_files.append(rel_path)
                    continue

                language = detect_language(file_path)
                text = raw_bytes.decode("utf-8", errors="replace")
                summary = self._summarize_text(rel_path, language, text)

                upserted = self.file_repo.upsert_file_and_summary(
                    project_id=project_id,
                    relative_path=rel_path,
                    file_hash=file_hash,
                    language=language,
                    file_size=scanned.size,
                    modified_at=modified_at,
                    summary=summary,
                    config_hash=self.settings.summary_config_hash,
                    is_new=(existing is None),
                )
                known_files_map[rel_path] = upserted["id"]
                known_paths.add(rel_path)
                changed_files.append(rel_path)
                updated_summaries += 1
                if self.invalidation_engine is not None and len(parsed_queue) < 1000:
                    parsed_queue.append((upserted["id"], rel_path, language, text, file_hash))

                if existing is not None:
                    stale_memories_marked += self.memory_repo.mark_stale_for_file(upserted["id"])

                extracted = self.extractor.extract(rel_path, language, text)
                if extracted or existing is not None:
                    self.memory_repo.replace_extracted_for_file(
                        project_id=project_id,
                        file_id=upserted["id"],
                        file_hash=file_hash,
                        items=[
                            {
                                "category": e.category,
                                "title": e.title,
                                "content": e.content,
                                "importance": e.importance,
                                "source_location": e.source_location,
                            }
                            for e in extracted
                        ],
                        is_new=(existing is None),
                    )

                if self.invalidation_engine is not None:
                    self.invalidation_engine.on_file_indexed(
                        project_id=project_id,
                        file_id=upserted["id"],
                        relative_path=rel_path,
                        language=language,
                        text=text,
                        change_type="modified" if existing is not None else "created",
                        old_hash=existing["file_hash"] if existing is not None else "",
                        new_hash=file_hash,
                        known_files_map=known_files_map,
                        known_paths=known_paths,
                        record_timeline=not is_bulk_init,
                        record_change=not is_bulk_init,
                        link_incoming=not is_bulk_init,
                    )

            for rel_path, old_rec in existing_records.items():
                if rel_path not in seen_paths:
                    file_id = self.file_repo.mark_deleted(project_id, rel_path)
                    removed_files.append(rel_path)
                    if file_id:
                        stale_memories_marked += self.memory_repo.mark_stale_for_file(file_id)
                        self.memory_repo.replace_extracted_for_file(project_id, file_id, "", [])
                        if self.invalidation_engine is not None:
                            self.invalidation_engine.intel_repo.delete_file_arch_graph(file_id)
                            self.invalidation_engine.on_file_deleted(
                                project_id=project_id,
                                file_id=file_id,
                                relative_path=rel_path,
                                old_hash=old_rec["file_hash"],
                            )

            if is_bulk_init and changed_files and self.invalidation_engine is not None:
                # Single-pass resolution for any forward-referenced relative imports during bulk init
                with self.file_repo.db.transaction() as conn:
                    unresolved = conn.execute(
                        """
                        SELECT d.id, f.relative_path AS source_rel, d.target_path
                        FROM dependencies d
                        JOIN files f ON f.id = d.source_file_id
                        WHERE d.project_id = ? AND d.target_file_id IS NULL AND d.relation_type = 'imports'
                        """,
                        (project_id,),
                    ).fetchall()
                    for row in unresolved:
                        resolved_rel = self.invalidation_engine.dep_analyzer.resolve_target_path(
                            row["source_rel"], row["target_path"], known_paths
                        )
                        if resolved_rel and resolved_rel in known_files_map:
                            conn.execute(
                                "UPDATE dependencies SET target_file_id = ?, target_path = ? WHERE id = ?",
                                (known_files_map[resolved_rel], resolved_rel, row["id"]),
                            )
                self.invalidation_engine.intel_repo.record_timeline_event(
                    project_id=project_id,
                    event_type="project_indexed",
                    title=f"Indexed {len(changed_files)} files",
                    details={"file_count": len(changed_files)},
                )

        if (changed_files or removed_files) and self.invalidation_engine is not None:
            try:
                active_files = self.file_repo.get_by_project(project_id, include_deleted=False)
                techs = self.tech_detector.detect(root, active_files)
                self.invalidation_engine.intel_repo.replace_project_technologies(
                    project_id, [t.to_dict() for t in techs]
                )
                detected_frameworks = {t.name for t in techs if t.category == "framework"}
                for fid, rpath, lang, ftext, fhash in parsed_queue:
                    parser = self.parser_registry.get_parser(lang, rpath)
                    if parser is None:
                        continue
                    try:
                        res = parser.parse(
                            project_id=project_id,
                            file_id=fid,
                            rel_path=rpath,
                            language=lang,
                            text=ftext,
                            file_hash=fhash,
                        )
                        res = apply_framework_adapters(
                            detected_frameworks=detected_frameworks,
                            project_id=project_id,
                            file_id=fid,
                            rel_path=rpath,
                            language=lang,
                            text=ftext,
                            file_hash=fhash,
                            result=res,
                        )
                        self.invalidation_engine.intel_repo.replace_file_arch_graph(
                            project_id=project_id,
                            file_id=fid,
                            symbols=[s.__dict__ for s in res.symbols],
                            relationships=[r.__dict__ for r in res.relationships],
                            parser_version=parser.parser_version,
                        )
                    except Exception:
                        continue
            except Exception:
                pass

        return SyncStats(
            changed_files=changed_files,
            unchanged_files=unchanged_files,
            removed_files=removed_files,
            updated_summaries=updated_summaries,
            stale_memories_marked=stale_memories_marked,
        )

    def sync_single_file(self, project_id: str, root_path: Path, relative_path: str) -> str:
        """Incrementally index, skip, or mark deleted a single relative file path.

        Returns one of: 'updated', 'unchanged', 'deleted', 'excluded'.
        """
        root = root_path.resolve()
        file_path = (root / relative_path).resolve()

        if not file_path.is_relative_to(root):
            return "excluded"

        if not file_path.exists() or not file_path.is_file():
            existing_del = self.file_repo.get_by_relative_path(project_id, relative_path)
            file_id = self.file_repo.mark_deleted(project_id, relative_path)
            if file_id:
                self.memory_repo.mark_stale_for_file(file_id)
                self.memory_repo.replace_extracted_for_file(project_id, file_id, "", [])
                if self.invalidation_engine is not None:
                    self.invalidation_engine.on_file_deleted(
                        project_id=project_id,
                        file_id=file_id,
                        relative_path=relative_path,
                        old_hash=existing_del["file_hash"] if existing_del else "",
                    )
                return "deleted"
            return "unchanged"

        if self.scanner.is_excluded_path(root, file_path):
            return "excluded"

        try:
            stat = file_path.stat()
            if stat.st_size > self.settings.max_file_size_bytes:
                return "excluded"
            raw_bytes = file_path.read_bytes()
        except OSError:
            return "excluded"

        if b"\x00" in raw_bytes[:4096]:
            return "excluded"

        file_hash = hashlib.sha256(raw_bytes).hexdigest()
        existing = self.file_repo.get_by_relative_path(project_id, relative_path)
        if existing is not None and existing["status"] == "indexed" and existing["file_hash"] == file_hash:
            return "unchanged"

        language = detect_language(file_path)
        modified_at = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat()
        text = raw_bytes.decode("utf-8", errors="replace")
        summary = self._summarize_text(relative_path, language, text)

        upserted = self.file_repo.upsert_file_and_summary(
            project_id=project_id,
            relative_path=relative_path,
            file_hash=file_hash,
            language=language,
            file_size=stat.st_size,
            modified_at=modified_at,
            summary=summary,
            config_hash=self.settings.summary_config_hash,
        )
        if existing is not None:
            self.memory_repo.mark_stale_for_file(upserted["id"])

        extracted = self.extractor.extract(relative_path, language, text)
        self.memory_repo.replace_extracted_for_file(
            project_id=project_id,
            file_id=upserted["id"],
            file_hash=file_hash,
            items=[
                {
                    "category": e.category,
                    "title": e.title,
                    "content": e.content,
                    "importance": e.importance,
                    "source_location": e.source_location,
                }
                for e in extracted
            ],
        )
        if self.invalidation_engine is not None:
            self.invalidation_engine.on_file_indexed(
                project_id=project_id,
                file_id=upserted["id"],
                relative_path=relative_path,
                language=language,
                text=text,
                change_type="modified" if existing is not None else "created",
                old_hash=existing["file_hash"] if existing is not None else "",
                new_hash=file_hash,
            )
        return "updated"

    def _summarize_text(self, rel_path: str, language: str, text: str) -> str:
        """Generate a deterministic, content-aware summary from decoded text."""
        return summarize_content(rel_path, language, text, max_chars=self.settings.summary_max_chars)
