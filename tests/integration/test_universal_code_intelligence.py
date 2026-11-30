from __future__ import annotations

import json
import time
from pathlib import Path

from context_memory.app import ContextMemoryApp
from context_memory.dashboard.services.architecture_service import ArchitectureDashboardService
from context_memory.indexing.parsers import default_parser_registry


def test_mixed_react_ts_nextjs_css_and_fastapi_python(tmp_path: Path) -> None:
    proj = tmp_path / "fullstack_app"
    (proj / "app" / "dashboard").mkdir(parents=True)
    (proj / "backend").mkdir(parents=True)

    (proj / "package.json").write_text(
        json.dumps({"name": "web", "dependencies": {"react": "^18.0.0", "next": "^14.0.0"}}),
        encoding="utf-8",
    )
    (proj / "tsconfig.json").write_text("{}", encoding="utf-8")
    (proj / "app" / "dashboard" / "page.tsx").write_text(
        """'use client';
import { Card } from './Card';
export interface UserProps { id: string; }
export function useUserData() { return { ok: true }; }
export function DashboardPage() {
  const handleClick = () => {};
  return <main onClick={handleClick}><Card /></main>;
}
""",
        encoding="utf-8",
    )
    (proj / "app" / "dashboard" / "Card.tsx").write_text(
        "export function Card() { return <div />; }\n",
        encoding="utf-8",
    )
    (proj / "app" / "dashboard" / "styles.css").write_text(
        ".card-box { display: flex; }\n",
        encoding="utf-8",
    )
    (proj / "pyproject.toml").write_text(
        '[project]\nname = "api"\ndependencies = ["fastapi>=0.110.0"]\n',
        encoding="utf-8",
    )
    (proj / "backend" / "api.py").write_text(
        """def get_db():
    return None

@app.get("/items")
def list_items():
    return Depends(get_db)
""",
        encoding="utf-8",
    )

    cm = ContextMemoryApp.create(db_path=tmp_path / "cm.db")
    try:
        res = cm.projects.initialize(str(proj))
        pid = res["project_id"]
        svc = ArchitectureDashboardService(cm)

        techs = cm.intel_repo.get_project_technologies(pid)
        tech_names = {t["name"] for t in techs}
        assert {"React", "Next.js", "FastAPI", "typescript", "python", "css"} <= tech_names

        det_react = svc.get_detailed_graph(pid, framework="React")
        react_types = {n["node_kind"] for n in det_react["nodes"]}
        assert "Hook" in react_types
        assert "Component" in react_types

        det_next = svc.get_detailed_graph(pid, framework="Next.js")
        assert any(n["node_kind"] == "Route" for n in det_next["nodes"])

        det_fa = svc.get_detailed_graph(pid, framework="FastAPI")
        assert any(n["node_kind"] == "Endpoint" and "GET /items" in n["symbol_name"] for n in det_fa["nodes"])
        py_norm = cm.intel_repo.get_normalized_arch_graph(pid, language="python")
        assert any(r["relationship_type"] == "DEPENDS_ON" for r in py_norm["relationships"])
    finally:
        cm.db.close()


def test_cpp_java_spring_dart_flutter_php_laravel_and_incremental_sync(tmp_path: Path) -> None:
    proj = tmp_path / "polyglot_repo"
    proj.mkdir()

    # C / C++ / CMake
    (proj / "CMakeLists.txt").write_text("project(core_engine)\nadd_executable(engine main.cpp)\n", encoding="utf-8")
    (proj / "engine.cpp").write_text(
        """#include "engine.hpp"
namespace Core {
class BaseEngine {
public:
  virtual void run() {}
};
class FastEngine : public BaseEngine {
public:
  void execute() {}
};
}
""",
        encoding="utf-8",
    )
    # Java + Spring Boot
    (proj / "pom.xml").write_text("<project><dependencies><dependency><artifactId>spring-boot-starter-web</artifactId></dependency></dependencies></project>", encoding="utf-8")
    (proj / "UserController.java").write_text(
        """package com.example.api;
import org.springframework.web.bind.annotation.GetMapping;
public class UserController {
  @GetMapping("/users")
  public String listUsers() { return "ok"; }
}
""",
        encoding="utf-8",
    )
    # Dart + Flutter
    (proj / "pubspec.yaml").write_text("name: mobile_app\ndependencies:\n  flutter:\n    sdk: flutter\n", encoding="utf-8")
    (proj / "home_page.dart").write_text(
        """import 'package:flutter/material.dart';
class HomePage extends StatelessWidget {
  Widget build(BuildContext context) {
    Navigator.pushNamed(context, '/details');
    return Container();
  }
}
""",
        encoding="utf-8",
    )
    # PHP + Laravel
    (proj / "composer.json").write_text(json.dumps({"require": {"laravel/framework": "^11.0"}}), encoding="utf-8")
    (proj / "web.php").write_text("<?php\nRoute::get('/posts', [PostController::class, 'index']);\n", encoding="utf-8")

    # Go, Rust, Ruby, SQL, Malformed Python
    (proj / "server.go").write_text("package main\ntype Server struct {}\nfunc Start() {}\n", encoding="utf-8")
    (proj / "lib.rs").write_text("pub trait Runner { fn run(&self); }\npub struct Worker {}\n", encoding="utf-8")
    (proj / "schema.sql").write_text("CREATE TABLE users (id TEXT PRIMARY KEY);\nCREATE VIEW active_users AS SELECT * FROM users;\n", encoding="utf-8")
    (proj / "broken.py").write_text("def broken(:\n  pass\n", encoding="utf-8")

    cm = ContextMemoryApp.create(db_path=tmp_path / "cm2.db")
    try:
        t0 = time.perf_counter()
        init_res = cm.projects.initialize(str(proj))
        elapsed_ms = (time.perf_counter() - t0) * 1000
        assert elapsed_ms < 5000
        pid = init_res["project_id"]
        svc = ArchitectureDashboardService(cm)

        tech_names = {t["name"] for t in cm.intel_repo.get_project_technologies(pid)}
        assert {"CMake", "Spring Boot", "Flutter", "Laravel", "cpp", "java", "dart", "php", "go", "rust", "sql"} <= tech_names

        # Check C++, Spring Boot, Flutter, Laravel, Go, Rust, SQL in Detailed Graph
        cpp_g = svc.get_detailed_graph(pid, language="cpp")
        assert any(n["symbol_name"] == "FastEngine" and n["node_kind"] == "Class" for n in cpp_g["nodes"])

        spring_g = svc.get_detailed_graph(pid, framework="Spring Boot")
        assert any(n["node_kind"] == "Endpoint" and "GET /users" in n["symbol_name"] for n in spring_g["nodes"])

        flutter_g = svc.get_detailed_graph(pid, framework="Flutter")
        assert any(n["node_kind"] == "Route" and n["symbol_name"] == "/details" for n in flutter_g["nodes"])

        sql_g = svc.get_detailed_graph(pid, language="sql")
        assert {"Database Table", "Database View"} <= {n["node_kind"] for n in sql_g["nodes"]}

        # Malformed Python did not abort initialization; file node preserved with parse_error
        broken_g = cm.intel_repo.get_normalized_arch_graph(pid, language="python")
        assert any(s["file_path"] == "broken.py" and s["extraction_status"] == "parse_error" for s in broken_g["symbols"])

        # Incremental update & deletion
        (proj / "server.go").unlink()
        sync_res = cm.indexer.sync_project(pid, proj)
        assert "server.go" in sync_res.removed_files
        go_g = svc.get_detailed_graph(pid, language="go")
        assert len(go_g["nodes"]) == 0
    finally:
        cm.db.close()


def test_parser_registry_capabilities_and_remaining_languages() -> None:
    reg = default_parser_registry()
    caps = reg.list_capabilities()
    assert len(caps) >= 8
    for lang, code, expected in [
        ("kotlin", "class AppService { fun ping() {} }", "AppService"),
        ("csharp", "namespace App { public class Repo { public void Save() {} } }", "Repo"),
        ("swift", "class ViewModel { func load() {} }", "ViewModel"),
        ("ruby", "class JobRunner\n  def perform\n  end\nend\n", "JobRunner"),
        ("bash", "deploy() {\n  echo ok\n}\n", "deploy"),
    ]:
        p = reg.get_parser(lang, f"sample.{lang}")
        assert p is not None
        out = p.parse(project_id="p1", file_id="f1", rel_path=f"sample.{lang}", language=lang, text=code, file_hash="abc")
        assert any(s.symbol_name == expected for s in out.symbols), f"Missing {expected} for {lang}"
