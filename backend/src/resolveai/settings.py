"""Environment access. Connection strings come from the environment only."""

import os
from datetime import UTC, datetime
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[3]

# Real environment variables win over the .env file.
load_dotenv(REPO_ROOT / ".env", override=False)


class MissingSetting(RuntimeError):
    pass


def require_env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise MissingSetting(f"{name} is not set. Copy .env.example to .env or export it.")
    return value


def current_time() -> datetime:
    """The point in time the API works at. The demo data ends on a fixed date, so it can be pinned."""
    pinned = os.environ.get("DEMO_AS_OF")
    if not pinned:
        return datetime.now(UTC)
    moment = datetime.fromisoformat(pinned)
    if moment.tzinfo is None:
        raise MissingSetting("DEMO_AS_OF needs a UTC offset, such as 2026-06-30T12:00:00+00:00")
    return moment


def tenants_dir() -> Path:
    return Path(os.environ.get("RESOLVEAI_TENANTS_DIR") or REPO_ROOT / "tenants")
