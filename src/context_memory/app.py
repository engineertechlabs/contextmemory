"""Application service wiring for Context Memory MCP."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from context_memory.config.settings import Settings
from context_memory.core.consistency_engine import ConsistencyEngine
from context_memory.core.context_engine import ContextEngine
from context_memory.core.invalidation_engine import InvalidationEngine
from context_memory.core.memory_manager import MemoryManager
from context_memory.core.project_manager import ProjectManager
from context_memory.core.ranking_engine import RankingEngine
from context_memory.core.session_manager import SessionManager
from context_memory.core.task_manager import TaskManager
from context_memory.indexing.dependency_analyzer import DependencyAnalyzer
from context_memory.indexing.file_indexer import FileIndexer
from context_memory.indexing.file_watcher import FileWatcherManager, SyncWorker
from context_memory.indexing.git_analyzer import GitAnalyzer
from context_memory.indexing.scanner import ProjectScanner
from context_memory.integrations.agents.registry import AgentAdapterRegistry
from context_memory.integrations.hooks import LifecycleManager
from context_memory.monitoring.metrics import MetricsService
from context_memory.retrieval.context_builder import ContextBuilder
from context_memory.retrieval.fulltext import FullTextSearch
from context_memory.storage.database import Database
from context_memory.storage.repositories.analytics import AnalyticsRepository
from context_memory.storage.repositories.dirty_files import DirtyFileRepository
from context_memory.storage.repositories.files import FileRepository
from context_memory.storage.repositories.intelligence import IntelligenceRepository
from context_memory.storage.repositories.memories import MemoryRepository
from context_memory.storage.repositories.projects import ProjectRepository
from context_memory.storage.repositories.sessions import SessionRepository
from context_memory.storage.repositories.tasks import TaskRepository


@dataclass
class ContextMemoryApp:
    """Wired container of all Context Memory services."""

    settings: Settings
    db: Database
    project_repo: ProjectRepository
    file_repo: FileRepository
    memory_repo: MemoryRepository
    session_repo: SessionRepository
    task_repo: TaskRepository
    analytics_repo: AnalyticsRepository
    dirty_repo: DirtyFileRepository
    intel_repo: IntelligenceRepository
    indexer: FileIndexer
    sync_worker: SyncWorker
    watcher: FileWatcherManager
    projects: ProjectManager
    memories: MemoryManager
    sessions: SessionManager
    tasks: TaskManager
    context: ContextEngine
    invalidation: InvalidationEngine
    consistency: ConsistencyEngine
    lifecycle: LifecycleManager
    adapter_registry: AgentAdapterRegistry
    metrics: MetricsService

    def start_background_services(self) -> None:
        """Start background sync worker and watch all registered projects if enabled."""
        if not self.settings.watcher_enabled:
            return
        self.watcher.start()
        for proj in self.project_repo.list_all():
            root = Path(proj["root_path"])
            if root.is_dir():
                self.watcher.watch_project(proj["id"], root)

    def shutdown(self) -> None:
        """Cleanly stop filesystem watcher, background sync worker, and SQLite connections."""
        self.watcher.stop()
        self.db.close()

    @classmethod
    def create(
        cls,
        config_path: Path | None = None,
        db_path: Path | None = None,
    ) -> ContextMemoryApp:
        settings = Settings.load(config_path=config_path, db_path_override=db_path)
        db = Database(settings.db_path)
        db.initialize()

        project_repo = ProjectRepository(db)
        file_repo = FileRepository(db)
        memory_repo = MemoryRepository(db)
        session_repo = SessionRepository(db)
        task_repo = TaskRepository(db)
        analytics_repo = AnalyticsRepository(db)
        dirty_repo = DirtyFileRepository(db)
        intel_repo = IntelligenceRepository(db)

        scanner = ProjectScanner(settings)
        dep_analyzer = DependencyAnalyzer()
        invalidation = InvalidationEngine(
            file_repo=file_repo,
            memory_repo=memory_repo,
            session_repo=session_repo,
            task_repo=task_repo,
            intel_repo=intel_repo,
            dep_analyzer=dep_analyzer,
        )
        indexer = FileIndexer(settings, scanner, file_repo, memory_repo, invalidation_engine=invalidation)
        git_analyzer = GitAnalyzer()
        sync_worker = SyncWorker(settings, project_repo, dirty_repo, indexer)
        watcher = FileWatcherManager(settings, scanner, dirty_repo, sync_worker)
        fts = FullTextSearch(db)
        ranking = RankingEngine()
        builder = ContextBuilder(settings)

        projects = ProjectManager(
            project_repo=project_repo,
            file_repo=file_repo,
            memory_repo=memory_repo,
            session_repo=session_repo,
            scanner=scanner,
            indexer=indexer,
            git_analyzer=git_analyzer,
        )
        memories = MemoryManager(project_repo=project_repo, memory_repo=memory_repo, fts=fts, file_repo=file_repo)
        context = ContextEngine(
            settings=settings,
            project_repo=project_repo,
            file_repo=file_repo,
            memory_repo=memory_repo,
            analytics_repo=analytics_repo,
            dirty_repo=dirty_repo,
            indexer=indexer,
            sync_worker=sync_worker,
            fts=fts,
            ranking=ranking,
            builder=builder,
        )
        consistency = ConsistencyEngine(
            project_repo=project_repo,
            file_repo=file_repo,
            memory_repo=memory_repo,
            session_repo=session_repo,
            task_repo=task_repo,
            dirty_repo=dirty_repo,
            intel_repo=intel_repo,
        )
        adapter_registry = AgentAdapterRegistry()
        sessions = SessionManager(
            project_repo=project_repo,
            session_repo=session_repo,
            memory_manager=memories,
            task_repo=task_repo,
            file_repo=file_repo,
            projects=projects,
            context_engine=context,
            adapter_registry=adapter_registry,
        )
        tasks = TaskManager(
            project_repo=project_repo,
            session_repo=session_repo,
            task_repo=task_repo,
            file_repo=file_repo,
            memory_manager=memories,
        )
        lifecycle = LifecycleManager(
            projects=projects,
            sessions=sessions,
            memories=memories,
            context=context,
            dirty_repo=dirty_repo,
        )
        adapter_registry = AgentAdapterRegistry(lifecycle_manager=lifecycle)
        sessions.adapter_registry = adapter_registry

        metrics = MetricsService(
            db=db,
            project_repo=project_repo,
            analytics_repo=analytics_repo,
            dirty_repo=dirty_repo,
            memory_repo=memory_repo,
            session_repo=session_repo,
            task_repo=task_repo,
            watcher=watcher,
        )

        return cls(
            settings=settings,
            db=db,
            project_repo=project_repo,
            file_repo=file_repo,
            memory_repo=memory_repo,
            session_repo=session_repo,
            task_repo=task_repo,
            analytics_repo=analytics_repo,
            dirty_repo=dirty_repo,
            intel_repo=intel_repo,
            indexer=indexer,
            sync_worker=sync_worker,
            watcher=watcher,
            projects=projects,
            memories=memories,
            sessions=sessions,
            tasks=tasks,
            context=context,
            invalidation=invalidation,
            consistency=consistency,
            lifecycle=lifecycle,
            adapter_registry=adapter_registry,
            metrics=metrics,
        )
