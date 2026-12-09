"""Configuration: one immutable ``Settings`` object built from environment variables.

``load_env_file`` is a deliberately tiny ``.env`` reader. It reads exactly one file
that you point it at and never searches parent directories, so a stray env file
elsewhere on the machine cannot be picked up by accident.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import time
from pathlib import Path
from zoneinfo import ZoneInfo


def load_env_file(path: Path, environ: dict[str, str]) -> None:
    """Load ``KEY=VALUE`` lines from ``path`` into ``environ`` (existing keys win)."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip().strip("'\"")
        environ.setdefault(key.strip(), value)


def _parse_hhmm(text: str) -> time:
    hour, _, minute = text.partition(":")
    return time(int(hour), int(minute))


@dataclass(frozen=True)
class Settings:
    """All tunables. Defaults are conservative; secrets default to empty (fail closed)."""

    webhook_secret: str = ""
    admin_token: str = ""
    timezone: str = "Asia/Kolkata"
    window_start: time = time(9, 20)
    window_end: time = time(15, 15)
    max_qty: int = 100
    max_position: int = 200
    daily_loss_limit: float = 5000.0
    duplicate_window_seconds: int = 30
    slippage_bps: float = 1.0
    paper_db_path: str = "data/paper_broker.db"
    bridge_db_path: str = "data/bridge.db"
    log_path: str = "logs/bridge.log"

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> Settings:
        d = cls()
        return cls(
            webhook_secret=env.get("WEBHOOK_SECRET", ""),
            admin_token=env.get("ADMIN_TOKEN", ""),
            timezone=env.get("TIMEZONE", d.timezone),
            window_start=_parse_hhmm(env.get("WINDOW_START", "09:20")),
            window_end=_parse_hhmm(env.get("WINDOW_END", "15:15")),
            max_qty=int(env.get("MAX_QTY", d.max_qty)),
            max_position=int(env.get("MAX_POSITION", d.max_position)),
            daily_loss_limit=float(env.get("DAILY_LOSS_LIMIT", d.daily_loss_limit)),
            duplicate_window_seconds=int(
                env.get("DUPLICATE_WINDOW_SECONDS", d.duplicate_window_seconds)
            ),
            slippage_bps=float(env.get("SLIPPAGE_BPS", d.slippage_bps)),
            paper_db_path=env.get("PAPER_DB_PATH", d.paper_db_path),
            bridge_db_path=env.get("BRIDGE_DB_PATH", d.bridge_db_path),
            log_path=env.get("LOG_PATH", d.log_path),
        )
