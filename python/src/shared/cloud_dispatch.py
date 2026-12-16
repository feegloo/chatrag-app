"""Detect the on-demand Cloud Run indexing execution mode."""

from __future__ import annotations

import os


def is_cloud_mode() -> bool:
    mode = os.getenv("WORKER_MODE", "local").lower()
    return mode == "cloud_run"
