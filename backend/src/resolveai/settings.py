"""Environment access. Connection strings come from the environment only."""

import os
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


def tenants_dir() -> Path:
    return Path(os.environ.get("RESOLVEAI_TENANTS_DIR") or REPO_ROOT / "tenants")
