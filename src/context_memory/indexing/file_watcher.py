"""Filesystem monitoring (Watchdog), debounced dirty-file queue, and background sync worker."""

from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from typing import Any

from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer

from context_memory.config.settings import Settings
from context_memory.indexing.file_indexer import FileIndexer
from context_memory.indexing.scanner import ProjectScanner
from context_memory.storage.repositories.dirty_files import DirtyFileRepository
from context_memory.storage.repositories.projects import ProjectRepository

logger = logging.getLogger(__name__)


class _ProjectEventHandler(FileSystemEventHandler):
    """Lightweight Watchdog event handler that filters, debounces, and enqueues dirty files."""

    def __init__(
        self,
        project_id: str,
        root_path: Path,
        scanner: ProjectScanner,
        dirty_repo: DirtyFileRepository,
        worker: SyncWorker,
        debounce_seconds: float,
    ) -> None:
        self.project_id = project_id
        self.root_path = root_path.resolve()
        self.scanner = scanner
        self.dirty_repo = dirty_repo
        self.worker = worker
        self.debounce_seconds = max(0.05, debounce_seconds)
        self._lock = threading.Lock()
        self._timers: dict[str, threading.Timer] = {}
        self._stopped = False

    def stop(self) -> None:
        with self._lock:
            self._stopped = True
            for timer in self._timers.values():
                timer.cancel()
            self._timers.clear()

    def on_any_event(self, event: FileSystemEvent) -> None:
        if event.is_directory:
            return
        event_type = str(event.event_type)
        if event_type not in {"created", "modified", "deleted", "moved"}:
            return

        src = Path(str(event.src_path))
        self._handle_path(src, "deleted" if event_type == "moved" else event_type)

        dest_path = getattr(event, "dest_path", None)
        if event_type == "moved" and dest_path:
            self._handle_path(Path(str(dest_path)), "created")

    def _handle_path(self, candidate: Path, event_type: str) -> None:
        try:
            resolved = candidate.resolve()
        except OSError:
            resolved = candidate.absolute()

        if not resolved.is_relative_to(self.root_path):
            return
        if self.scanner.is_excluded_path(self.root_path, resolved):
            return

        rel_path = resolved.relative_to(self.root_path).as_posix()
        with self._lock:
            if self._stopped:
                return
            existing = self._timers.pop(rel_path, None)
            if existing is not None:
                existing.cancel()

            timer = threading.Timer(
                self.debounce_seconds,
                self._flush_dirty,
                args=(rel_path, event_type),
            )
            timer.daemon = True
            self._timers[rel_path] = timer
            timer.start()

    def _flush_dirty(self, rel_path: str, event_type: str) -> None:
        with self._lock:
            self._timers.pop(rel_path, None)
            if self._stopped:
                return
        try:
            self.dirty_repo.enqueue(self.project_id, rel_path, event_type)
            self.worker.notify()
        except Exception:
            logger.exception("Failed to enqueue dirty file %s for project %s", rel_path, self.project_id)


class SyncWorker:
    """Bounded background worker consuming dirty-file events and running periodic reconciliation."""

    def __init__(
        self,
        settings: Settings,
        project_repo: ProjectRepository,
        dirty_repo: DirtyFileRepository,
        indexer: FileIndexer,
    ) -> None:
        self.settings = settings
        self.project_repo = project_repo
        self.dirty_repo = dirty_repo
        self.indexer = indexer
        self._cond = threading.Condition()
        self._stop_event = threading.Event()
        self._threads: list[threading.Thread] = []
        self._last_reconciliation = time.monotonic()

    @property
    def is_running(self) -> bool:
        return any(t.is_alive() for t in self._threads)

    def start(self) -> None:
        if self.is_running:
            return
        self._stop_event.clear()
        self.dirty_repo.reset_stale_processing()
        self._last_reconciliation = time.monotonic()
        self._threads = []
        for idx in range(self.settings.worker_count):
            t = threading.Thread(target=self._run_loop, name=f"cm-sync-worker-{idx}", daemon=True)
            t.start()
            self._threads.append(t)

    def stop(self, timeout: float = 5.0) -> None:
        self._stop_event.set()
        with self._cond:
            self._cond.notify_all()
        for t in self._threads:
            t.join(timeout=timeout)
        self._threads.clear()

    def notify(self) -> None:
        with self._cond:
            self._cond.notify_all()

    def process_pending_for_project(self, project_id: str) -> int:
        """Synchronously process all pending dirty entries for a project."""
        project = self.project_repo.get_by_id(project_id)
        if not project:
            return 0
        root = Path(project["root_path"])
        processed = 0
        while True:
            batch = self.dirty_repo.claim_pending(project_id=project_id, limit=50)
            if not batch:
                break
            for item in batch:
                try:
                    self.indexer.sync_single_file(project_id, root, item["relative_path"])
                    self.dirty_repo.mark_completed(item["id"])
                    processed += 1
                except Exception as exc:
                    logger.exception("Error syncing dirty file %s", item["relative_path"])
                    self.dirty_repo.mark_failed(item["id"], str(exc))
        return processed

    def wait_until_clean(self, project_id: str, timeout: float | None = None) -> bool:
        """Wait for project dirty files to drain; process synchronously if worker isn't running."""
        deadline = time.monotonic() + (timeout if timeout is not None else self.settings.sync_timeout_seconds)
        if not self.is_running:
            self.process_pending_for_project(project_id)
            return self.dirty_repo.count_pending(project_id) == 0

        while time.monotonic() < deadline:
            if self.dirty_repo.count_pending(project_id) == 0:
                return True
            self.notify()
            time.sleep(0.05)

        # Fallback: drain remaining pending items synchronously on timeout
        self.process_pending_for_project(project_id)
        return self.dirty_repo.count_pending(project_id) == 0

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            did_work = False
            batch = self.dirty_repo.claim_pending(limit=25)
            for item in batch:
                if self._stop_event.is_set():
                    break
                project = self.project_repo.get_by_id(item["project_id"])
                if not project:
                    self.dirty_repo.mark_completed(item["id"])
                    continue
                try:
                    self.indexer.sync_single_file(
                        item["project_id"],
                        Path(project["root_path"]),
                        item["relative_path"],
                    )
                    self.dirty_repo.mark_completed(item["id"])
                    did_work = True
                except Exception as exc:
                    logger.exception("Worker failed syncing %s", item["relative_path"])
                    self.dirty_repo.mark_failed(item["id"], str(exc))

            now = time.monotonic()
            if now - self._last_reconciliation >= self.settings.reconciliation_interval_seconds:
                self._last_reconciliation = now
                self._reconcile_all_projects()

            if not did_work and not self._stop_event.is_set():
                with self._cond:
                    self._cond.wait(timeout=1.0)

    def _reconcile_all_projects(self) -> None:
        for proj in self.project_repo.list_all():
            if self._stop_event.is_set():
                break
            root = Path(proj["root_path"])
            if root.exists():
                try:
                    self.indexer.sync_project(proj["id"], root, force=False, verify_hashes=True)
                except Exception:
                    logger.exception("Periodic reconciliation failed for project %s", proj["id"])


class FileWatcherManager:
    """Manages Watchdog observers for registered projects."""

    def __init__(
        self,
        settings: Settings,
        scanner: ProjectScanner,
        dirty_repo: DirtyFileRepository,
        worker: SyncWorker,
    ) -> None:
        self.settings = settings
        self.scanner = scanner
        self.dirty_repo = dirty_repo
        self.worker = worker
        self._lock = threading.Lock()
        self._observer: Any = None
        self._handlers: dict[str, _ProjectEventHandler] = {}
        self._watches: dict[str, Any] = {}

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._observer is not None and bool(self._observer.is_alive())

    def start(self) -> None:
        with self._lock:
            if self._observer is not None:
                return
            self._observer = Observer()
            self._observer.start()
        self.worker.start()

    def watch_project(self, project_id: str, root_path: Path) -> bool:
        """Start watching a project directory. Idempotent."""
        resolved = root_path.resolve()
        if not resolved.is_dir():
            return False
        with self._lock:
            if project_id in self._handlers:
                return True
            if self._observer is None:
                self._observer = Observer()
                self._observer.start()
            handler = _ProjectEventHandler(
                project_id=project_id,
                root_path=resolved,
                scanner=self.scanner,
                dirty_repo=self.dirty_repo,
                worker=self.worker,
                debounce_seconds=self.settings.debounce_seconds,
            )
            watch = self._observer.schedule(handler, str(resolved), recursive=True)
            self._handlers[project_id] = handler
            self._watches[project_id] = watch
        if not self.worker.is_running:
            self.worker.start()
        return True

    def stop(self, timeout: float = 5.0) -> None:
        with self._lock:
            for handler in self._handlers.values():
                handler.stop()
            self._handlers.clear()
            self._watches.clear()
            obs = self._observer
            self._observer = None
        if obs is not None:
            obs.stop()
            obs.join(timeout=timeout)
        self.worker.stop(timeout=timeout)

    def watched_project_ids(self) -> list[str]:
        with self._lock:
            return list(self._handlers.keys())
