"""Configuration from environment."""

from __future__ import annotations

import os

LINEAR_BASE_URL = os.environ.get("LINEAR_BASE_URL", "https://api.linear.app/graphql")


def get_client_id() -> str | None:
    """Return LINEAR_CLIENT_ID env var value, or None if not set."""
    value = os.environ.get("LINEAR_CLIENT_ID")
    return value if value else None
