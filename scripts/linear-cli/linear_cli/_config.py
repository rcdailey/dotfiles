"""Configuration from environment."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

LINEAR_BASE_URL = os.environ.get("LINEAR_BASE_URL", "https://api.linear.app/graphql")


def scratch_dir() -> Path:
    """Return the directory for files written for the agent: edit files and downloads.

    Prefers OpenCode's temp directory, which agents may read and edit without a permission prompt.
    """
    tmp = Path(tempfile.gettempdir())
    opencode_tmp = tmp / "opencode"
    return (opencode_tmp if opencode_tmp.is_dir() else tmp) / "linear"


def get_client_id() -> str | None:
    """Return LINEAR_CLIENT_ID env var value, or None if not set."""
    value = os.environ.get("LINEAR_CLIENT_ID")
    return value if value else None
