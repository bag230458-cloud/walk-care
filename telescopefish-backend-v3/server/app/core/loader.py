from __future__ import annotations

import importlib
from pathlib import Path
from typing import Any

APP_DIR = Path(__file__).resolve().parents[1]


def _module_dirs(base_dir: Path | None = None) -> list[Path]:
    root = base_dir if base_dir is not None else APP_DIR
    return [
        child
        for child in sorted(root.iterdir())
        if child.is_dir() and not child.name.startswith("_") and child.name != "core"
    ]


def discover_router_modules(base_dir: Path | None = None) -> list[Any]:
    routers: list[Any] = []
    for child in _module_dirs(base_dir):
        if not (child / "router.py").is_file():
            continue
        module = importlib.import_module(f"app.{child.name}.router")
        router = getattr(module, "router")
        routers.append(router)
    return routers


def discover_job_specs(base_dir: Path | None = None) -> list[tuple[float, Any]]:
    specs: list[tuple[float, Any]] = []
    for child in _module_dirs(base_dir):
        if not (child / "jobs.py").is_file():
            continue
        module = importlib.import_module(f"app.{child.name}.jobs")
        jobs = getattr(module, "JOBS", None)
        if jobs is None:
            continue
        for item in jobs:
            if not isinstance(item, (tuple, list)) or len(item) != 2:
                raise ValueError(f"invalid JOBS entry in app.{child.name}.jobs")
            interval, func = item
            if float(interval) <= 0 or not callable(func):
                raise ValueError(f"invalid JOBS entry in app.{child.name}.jobs")
            specs.append((float(interval), func))
    return specs
