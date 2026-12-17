"""Expand vector matches into chapter context without an LLM or database call."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from .chapters import chapters_from_serializable

_PAGE_HEADER_RE = re.compile(r"^# Page (\d+)\s*$", re.M)


@dataclass(frozen=True)
class ChapterSelection:
    """The chapter that best matches the retrieved rows."""

    file_name: str
    number: int
    title: str
    volume: str | None
    start_page: int
    end_page: int
    text: str
    # Last complete page kept when the text had to be cut; None when complete.
    truncated_after: int | None = None

    def contains(self, file_name: str | None, page: int | None) -> bool:
        return (
            file_name == self.file_name
            and page is not None
            and self.start_page <= int(page) <= self.end_page
        )


def _best_chapter_key(rows: list[dict]) -> tuple[str, int] | None:
    scores: dict[tuple[str, int], float] = {}
    for rank, row in enumerate(rows):
        number, name = row.get("chapter_number"), row.get("file_name")
        if number is not None and name:
            key = (name, number)
            scores[key] = scores.get(key, 0) + 1 / (rank + 1)
    return max(scores, key=scores.get) if scores else None


def _chapter_text_from_pages(storage_dir: str, name: str, start: int, end: int) -> str:
    # Preserve old bookmark-based indexes whose artifacts contain only ranges.
    raw_path = Path(storage_dir) / "_raw_text.json"
    if not raw_path.exists():
        return ""
    raw = json.loads(raw_path.read_text(encoding="utf-8")).get(name, "")
    headers = list(_PAGE_HEADER_RE.finditer(raw))
    parts = []
    for i, header in enumerate(headers):
        if start <= int(header[1]) <= end:
            stop = headers[i + 1].start() if i + 1 < len(headers) else len(raw)
            parts.append(raw[header.start() : stop].strip())
    return "\n\n".join(parts)


def cut_at_page_boundary(text: str, max_chars: int, first_page: int) -> tuple[str, int | None]:
    """Cut ``text`` to at most ``max_chars``, preferably right before a ``# Page N`` header.

    Returns the kept text and the last complete page, or ``(text, None)`` when no
    cut was needed.
    """
    if len(text) <= max_chars:
        return text, None
    head = text[:max_chars]
    headers = list(_PAGE_HEADER_RE.finditer(head))
    if len(headers) >= 2:
        # Drop the partial last page; the page before it is the last complete one.
        return head[: headers[-1].start()].rstrip(), int(headers[-2][1])
    last = int(headers[-1][1]) if headers else first_page
    return head.rstrip(), last


def select_chapter(storage_dir, rows, max_chars=60_000) -> ChapterSelection | None:
    if not storage_dir or not rows:
        return None
    path = Path(storage_dir) / "_chapters.json"
    if not path.exists():
        return None
    key = _best_chapter_key(rows)
    if key is None:
        return None
    name, number = key
    data = json.loads(path.read_text(encoding="utf-8"))
    chapters = chapters_from_serializable(data.get(name, []))
    target = next((c for c in chapters if c.number == number), None)
    if target is None:
        return None
    text = target.text or _chapter_text_from_pages(
        storage_dir, name, target.start_page, target.end_page
    )
    if not text:
        return None
    text, truncated_after = cut_at_page_boundary(text, max_chars, target.start_page)
    return ChapterSelection(
        file_name=name,
        number=target.number,
        title=target.chapter_name or target.title,
        volume=target.volume or None,
        start_page=target.start_page,
        end_page=target.end_page,
        text=text,
        truncated_after=truncated_after,
    )


def extract_chapter_context(storage_dir, rows, max_chars=60_000):
    """Flat chapter block used by the key-facts and professor prompts."""
    if not storage_dir or not rows:
        return ""
    path = Path(storage_dir) / "_chapters.json"
    if not path.exists():
        return ""
    key = _best_chapter_key(rows)
    if key is None:
        return ""
    name, number = key
    data = json.loads(path.read_text(encoding="utf-8"))
    chapters = chapters_from_serializable(data.get(name, []))
    target = next((c for c in chapters if c.number == number), None)
    if target is None:
        return ""
    combined = target.text or _chapter_text_from_pages(
        storage_dir, name, target.start_page, target.end_page
    )
    if not combined:
        return ""
    if len(combined) > max_chars:
        combined = combined[:max_chars] + "\n\n[... chapter truncated]"
    volume = f"{target.volume}, " if target.volume else ""
    return (
        f'[Full Chapter {target.number}: "{target.chapter_name or target.title}" '
        f"of {name}, {volume}pages {target.start_page}-{target.end_page}]\n\n{combined}"
    )
