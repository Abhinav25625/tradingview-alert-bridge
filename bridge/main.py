"""Entry point for uvicorn.

    uvicorn bridge.main:create --factory --host 127.0.0.1 --port 8000

Only ``<project>/.env`` is read (by explicit path); real environment variables win.
"""

from __future__ import annotations

import os
from dataclasses import replace
from pathlib import Path

from fastapi import FastAPI

from .app import create_app
from .config import Settings, load_env_file
from .logging_setup import setup_logging
from .notifiers import build_notifier

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def create() -> FastAPI:
    env = dict(os.environ)
    load_env_file(PROJECT_ROOT / ".env", env)
    settings = Settings.from_env(env)
    # Relative paths in the config are relative to the project, not the shell's cwd.
    settings = replace(
        settings,
        paper_db_path=str(PROJECT_ROOT / settings.paper_db_path),
        bridge_db_path=str(PROJECT_ROOT / settings.bridge_db_path),
        log_path=str(PROJECT_ROOT / settings.log_path),
    )
    setup_logging(settings.log_path)
    return create_app(settings, notifier=build_notifier(env))
