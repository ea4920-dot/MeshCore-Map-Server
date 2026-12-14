#!/usr/bin/env python3
"""Audit local Python imports against the explicit Docker runtime module list.

This is a static, conservative guard: it does not prove that a module is unused
by external CLI consumers, dynamic imports or third-party integrations.
"""
import argparse
import ast
from collections import deque
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]


def imports_in(path):
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.add(node.module)
    return names


def audit(root=ROOT):
    modules = {p.stem: p for p in root.glob("*.py")}
    for package in ("planning", "rf", "network", "wardriving"):
        modules.update({package + "." + p.stem: p for p in (root / package).glob("*.py") if p.stem != "__init__"})
    docker = (root / "Dockerfile").read_text(encoding="utf-8")
    copied = set(re.findall(r"^COPY\s+([A-Za-z_][A-Za-z_0-9]*\.py)\s+\.\s*$", docker, re.M))
    shipped = {name[:-3] for name in copied}
    for package in ("planning", "rf", "network", "wardriving"):
        shipped.update(package + "." + name[:-3] for name in re.findall(rf"^COPY {package}/([A-Za-z_][A-Za-z_0-9]*\.py) \./{package}/\s*$", docker, re.M) if name != "__init__.py")
        if any(name.startswith(package + ".") for name in shipped) and f"COPY {package}/__init__.py ./{package}/" not in docker:
            raise ValueError(f"Docker omits {package} package initializer")
    roots = {"app"}
    # The sync loop is started by scripts/start_server.sh, not imported by app.
    sync = root / "scripts" / "repeater_sync_loop.py"
    if sync.is_file():
        roots |= imports_in(sync) & modules.keys()
    dependencies = {name: imports_in(path) & modules.keys() for name, path in modules.items()}
    reachable = set(roots)
    queue = deque(sorted(roots))
    while queue:
        name = queue.popleft()
        for dependency in sorted(dependencies.get(name, ())):
            if dependency not in reachable:
                reachable.add(dependency)
                queue.append(dependency)
    missing = sorted(reachable - shipped)
    extra = sorted(shipped - reachable)
    return {"runtime_modules": sorted(reachable), "missing_docker_modules": missing,
            "non_runtime_docker_modules": extra,
            "not_imported_by_runtime": sorted(modules.keys() - reachable)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="fail when Docker omits runtime modules")
    args = parser.parse_args()
    result = audit()
    print("Runtime modules:", len(result["runtime_modules"]))
    for key in ("missing_docker_modules", "non_runtime_docker_modules", "not_imported_by_runtime"):
        print(key + ":", ", ".join(result[key]) or "none")
    if args.check and (result["missing_docker_modules"] or result["non_runtime_docker_modules"]):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
