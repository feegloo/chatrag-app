"""User-facing file names and links, without the heavy extractor dependencies."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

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


@dataclass(frozen=True)
class FileRef:
    """How a file is shown in the prompt: its original name and its public link."""

    title: str
    url: str | None = None


class FileResolver:
    """Map any name a file goes by (original or stored) to its original name and URL.

    ``uploaded_files`` comes from the backend, which knows both names and builds
    the exact ``/api/storage/<conversation>/<original name>`` link. Names it does
    not know fall back to the cleaned display name with no link — a guessed URL
    could 404 (the stored name does), so none is invented here.
    """

    def __init__(self, uploaded_files: list[dict] | None = None):
        self._refs: dict[str, FileRef] = {}
        for f in uploaded_files or []:
            original = (f.get("original_name") or "").strip()
            if not original:
                continue
            ref = FileRef(original, f.get("url") or None)
            for name in (original, f.get("stored_name")):
                if name:
                    self._refs.setdefault(_nfc(name), ref)

    def resolve(self, name: str | None) -> FileRef:
        if not name:
            return FileRef("")
        return self._refs.get(_nfc(name)) or FileRef(clean_file_name(name))


def _nfc(name: str) -> str:
    return unicodedata.normalize("NFC", name)
