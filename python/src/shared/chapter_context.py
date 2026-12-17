"""Expand vector matches into chapter context without an LLM or database call."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from .chapters import canonical_text, chapters_from_serializable

_PAGE_HEADER_RE = re.compile(r"^# Page (\d+)\s*$", re.M)


@dataclass(frozen=True)
class PageCut:
    """Result of cutting chapter text to a character budget.

    Exactly one of ``complete_until`` / ``partial_page`` is set when the text was
    cut: either the text ends after a complete page, or the budget fell inside
    a page and that page is kept only in part. Both are None when nothing was cut.
    """

    text: str
    complete_until: int | None = None
    partial_page: int | None = None

    @property
    def truncated(self) -> bool:
        return self.complete_until is not None or self.partial_page is not None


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
    # Set when the text had to be cut: the last complete page kept, or the page
    # the cut fell inside (kept only in part).
    truncated_after: int | None = None
    truncated_inside: int | None = None


def page_sections(text: str) -> dict[int, str]:
    """``{page: text}`` for every ``# Page N`` section of chapter text."""
    headers = list(_PAGE_HEADER_RE.finditer(text))
    sections: dict[int, str] = {}
    for i, header in enumerate(headers):
        stop = headers[i + 1].start() if i + 1 < len(headers) else len(text)
        sections[int(header[1])] = text[header.end() : stop].strip()
    return sections


def page_is_covered(section: str, raw_page: str, threshold: float = 0.95) -> bool:
    """True when the chapter's ``section`` of a page holds that whole page.

    Boundary pages (a chapter starting or ending mid-page) and a page cut by the
    budget hold only part of the raw page and are therefore not covered. Texts
    are compared letters-and-digits only, so line breaks and spacing don't
    matter; 8-char shingles tolerate small extraction differences.
    """
    raw = canonical_text(raw_page)
    if not raw:
        return True
    kept = canonical_text(section)
    if raw in kept:
        return True
    if len(kept) < threshold * len(raw):
        return False
    size = 8
    wanted = {raw[i : i + size] for i in range(max(1, len(raw) - size + 1))}
    present = {kept[i : i + size] for i in range(max(1, len(kept) - size + 1))}
    return len(wanted & present) >= threshold * len(wanted)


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


def cut_at_page_boundary(text: str, max_chars: int, first_page: int) -> PageCut:
    """Cut ``text`` to at most ``max_chars``, preferably right before a ``# Page N`` header.

    When the budget ends inside the first kept page there is no earlier header
    to cut at; the partial page is then kept and reported as ``partial_page``,
    never as a complete one.
    """
    if len(text) <= max_chars:
        return PageCut(text)
    head = text[:max_chars]
    headers = list(_PAGE_HEADER_RE.finditer(head))
    if len(headers) >= 2:
        # Drop the partial last page; the page before it is the last complete one.
        return PageCut(head[: headers[-1].start()].rstrip(), complete_until=int(headers[-2][1]))
    page = int(headers[-1][1]) if headers else first_page
    return PageCut(head.rstrip(), partial_page=page)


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
    cut = cut_at_page_boundary(text, max_chars, target.start_page)
    return ChapterSelection(
        file_name=name,
        number=target.number,
        title=target.chapter_name or target.title,
        volume=target.volume or None,
        start_page=target.start_page,
        end_page=target.end_page,
        text=cut.text,
        truncated_after=cut.complete_until,
        truncated_inside=cut.partial_page,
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
