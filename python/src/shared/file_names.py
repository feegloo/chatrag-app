"""User-facing file names and links, without the heavy extractor dependencies."""

from __future__ import annotations

import os
import re
from urllib.parse import quote

# Strip storage uniqueness suffix from filenames for display.
# Mirrors frontend cleanFileName: UUID prefix and 16-char base62 suffix.
_UUID_PREFIX_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}_", re.IGNORECASE
)
_SHORT_ID_SUFFIX_RE = re.compile(r"_[0-9A-Za-z]{16}(\.[^.]+)$")
_SHORT_ID_SUFFIX_NO_EXT_RE = re.compile(r"_[0-9A-Za-z]{16}$")


def clean_file_name(name: str) -> str:
    """Remove storage ID prefix/suffix from a filename for user-facing display."""
    name = _UUID_PREFIX_RE.sub("", name)
    result = _SHORT_ID_SUFFIX_RE.sub(r"\1", name)
    if result == name:
        result = _SHORT_ID_SUFFIX_NO_EXT_RE.sub("", name)
    return result


def public_file_url(conversation_id: str | None, file_name: str | None) -> str | None:
    """Absolute link to an uploaded file, served by the backend's /api/storage route.

    The backend resolves the original (display) name to the stored name, so the
    link uses the cleaned name. Returns None when PUBLIC_BASE_URL is not set,
    which keeps the link out of the prompt instead of inventing a host.
    """
    base = os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/")
    if not base or not conversation_id or not file_name:
        return None
    conversation = quote(conversation_id, safe="")
    name = quote(clean_file_name(file_name), safe="")
    return f"{base}/api/storage/{conversation}/{name}"
