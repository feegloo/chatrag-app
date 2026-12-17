"""Chapter detection for PDF documents.

Extracts chapter structure from PDFs using multiple strategies:
1. PDF TOC bookmarks (fitz.Document.get_toc()) — most reliable
2. Enhanced TOC extraction with chapter name detection from page content
3. Text-based pattern matching — fallback for PDFs without bookmarks

Supports Polish (Rozdział) and English (Chapter) chapter naming conventions,
plus "Spis treści" / "Table of Contents" parsing.
Also detects POV character names (e.g. TYRION, DAENERYS) from chapter pages.
"""

from __future__ import annotations

import logging
import re
import statistics
import unicodedata
from collections import Counter
from dataclasses import asdict, dataclass
from difflib import SequenceMatcher
from pathlib import Path

import pymupdf as fitz

from .pdf_text import normalize_pdf_text

logger = logging.getLogger(__name__)


@dataclass
class ChapterInfo:
    """A detected chapter with its page range."""

    number: int
    title: str
    start_page: int
    end_page: int  # inclusive
    chapter_name: str = ""  # extracted name/subtitle (e.g. POV character name)
    volume: str = ""
    number_in_volume: int | None = None
    text: str = ""  # Exact text between headings, including partial boundary pages.
    start_anchor: str = ""


# Patterns for text-based chapter detection (case-insensitive)
_CHAPTER_TEXT_RE = re.compile(
    r"^\s*(?:Rozdzia[lł]|Chapter|ROZDZIA[LŁ]|CHAPTER)\s+(\d+)",
    re.IGNORECASE | re.MULTILINE,
)

# Pattern for numbered chapter in TOC
_CHAPTER_TOC_RE = re.compile(
    r"^(?:Rozdzia[lł]|Chapter|ROZDZIA[LŁ]|CHAPTER)\s+(\d+)",
    re.IGNORECASE,
)

# Special TOC entries that are chapter-like (Prologue, Epilogue, etc.)
_SPECIAL_CHAPTER_RE = re.compile(
    r"^(?:Prolog(?:ue)?|Epilog(?:ue)?|Introduction|Wstęp|Zakończenie|Afterword|Foreword|Preface)$",
    re.IGNORECASE,
)

# Pattern to detect POV character name at the top of a chapter page
# Matches 1-3 uppercase words at the very start of the page
# Includes Polish diacritics and common punctuation (apostrophes, hyphens)
_POV_NAME_RE = re.compile(
    r"^\s*([A-Z][A-Z\s\u0104\u0106\u0118\u0141\u0143\u00D3\u015A\u0179\u017B'\u2018\u2019'-]{1,50})\s*\n",
)


def _extract_chapter_name_from_page(doc: fitz.Document, page_idx: int) -> str:
    """Try to extract a chapter name/subtitle from the first lines of a page.

    In many novels (e.g. ASOIAF), each chapter starts with a character name
    in all-caps (TYRION, DAENERYS, JON). This function extracts that name.
    """
    if page_idx < 0 or page_idx >= len(doc):
        return ""

    text = doc[page_idx].get_text()
    if not text:
        return ""

    m = _POV_NAME_RE.match(text)
    if m:
        name = m.group(1).strip()
        # Reject if it's too short or looks like a page marker
        if len(name) >= 2 and not name.isdigit():
            return name.title()

    return ""


def detect_chapters_from_toc(pdf_path: str) -> list[ChapterInfo]:
    """Extract chapter structure from PDF bookmarks/TOC.

    Uses fitz.Document.get_toc() which reads the PDF outline.
    Level-1 TOC entries matching chapter patterns are treated as chapters.
    Also detects Prologue/Epilogue and extracts POV character names from pages.
    """
    doc = fitz.open(str(pdf_path))
    total_pages = len(doc)
    toc = doc.get_toc()

    if not toc:
        doc.close()
        return []

    # Collect all chapter-like entries: numbered chapters + special entries
    raw_chapters: list[tuple[int, str, int]] = []  # (number, title, start_page)
    prologue_number = 0  # Prologue gets number 0
    next_number = 1

    for level, title, page in toc:
        if level != 1:
            continue

        title_stripped = title.strip()
        m = _CHAPTER_TOC_RE.match(title_stripped)
        if m:
            raw_chapters.append((int(m.group(1)), title_stripped, page))
            next_number = max(next_number, int(m.group(1)) + 1)
        elif _SPECIAL_CHAPTER_RE.match(title_stripped):
            if title_stripped.lower().startswith(
                ("prolog", "wstęp", "introduction", "foreword", "preface")
            ):
                raw_chapters.append((prologue_number, title_stripped, page))
                prologue_number -= 1  # Handle multiple prologues
            else:
                raw_chapters.append((next_number, title_stripped, page))
                next_number += 1

    if not raw_chapters:
        doc.close()
        return []

    # Sort by page to ensure correct ordering
    raw_chapters.sort(key=lambda c: c[2])

    # Compute end_page and extract chapter names from page content
    chapters: list[ChapterInfo] = []
    for i, (number, title, start_page) in enumerate(raw_chapters):
        end_page = raw_chapters[i + 1][2] - 1 if i + 1 < len(raw_chapters) else total_pages

        # Try to extract a chapter name from the first page
        chapter_name = _extract_chapter_name_from_page(doc, start_page - 1)

        chapters.append(
            ChapterInfo(
                number=number,
                title=title,
                start_page=start_page,
                end_page=end_page,
                chapter_name=chapter_name,
            )
        )

    doc.close()

    logger.info(
        f"📖 Detected {len(chapters)} chapters from TOC in {Path(pdf_path).name}"
        + (
            f" (with names: {sum(1 for c in chapters if c.chapter_name)}/{len(chapters)})"
            if any(c.chapter_name for c in chapters)
            else ""
        )
    )
    return chapters


def detect_chapters_from_text(pdf_path: str) -> list[ChapterInfo]:
    """Detect chapters by scanning page text for chapter heading patterns.

    Fallback for PDFs without TOC bookmarks. Looks for lines like:
    "Rozdział 1", "Chapter 2", "CHAPTER 3", etc.
    """
    doc = fitz.open(str(pdf_path))
    total_pages = len(doc)

    raw_chapters: list[tuple[int, str, int]] = []  # (number, title, page_num)
    for page_idx in range(total_pages):
        text = doc[page_idx].get_text()
        for m in _CHAPTER_TEXT_RE.finditer(text):
            chapter_num = int(m.group(1))
            title = m.group(0).strip()
            page_num = page_idx + 1
            # Avoid duplicate detections of the same chapter
            if not any(c[0] == chapter_num for c in raw_chapters):
                raw_chapters.append((chapter_num, title, page_num))

    doc.close()

    if not raw_chapters:
        return []

    # Sort by page number to ensure correct ordering
    raw_chapters.sort(key=lambda c: c[2])

    chapters: list[ChapterInfo] = []
    for i, (number, title, start_page) in enumerate(raw_chapters):
        end_page = raw_chapters[i + 1][2] - 1 if i + 1 < len(raw_chapters) else total_pages
        chapters.append(
            ChapterInfo(
                number=number,
                title=title,
                start_page=start_page,
                end_page=end_page,
            )
        )

    logger.info(f"📖 Detected {len(chapters)} chapters from text in {Path(pdf_path).name}")
    return chapters


def detect_chapters(pdf_path: str) -> list[ChapterInfo]:
    """Detect chapters using TOC first, falling back to text-based detection.

    Returns empty list if no chapters found.
    """
    # Strategy 1: PDF TOC bookmarks (most reliable)
    chapters = detect_chapters_from_toc(pdf_path)
    if chapters:
        return chapters

    # Layout fallback handles roman-numeral headings without chapter bookmarks.
    chapters = detect_chapters_from_layout(pdf_path)
    if chapters:
        return chapters

    # Strategy 2: Text-based pattern matching
    chapters = detect_chapters_from_text(pdf_path)
    if chapters:
        return chapters

    logger.info(f"📖 No chapters detected in {Path(pdf_path).name}")
    return []


def build_page_to_chapter_map(chapters: list[ChapterInfo]) -> dict[int, int]:
    """Build a mapping from page number to chapter number.

    Returns {page_number: chapter_number} for all pages that belong to a chapter.
    Pages before the first chapter or after the last are not included.
    """
    page_map: dict[int, int] = {}
    for ch in chapters:
        for page in range(ch.start_page, ch.end_page + 1):
            page_map[page] = ch.number
    return page_map


def chapters_to_serializable(chapters: list[ChapterInfo]) -> list[dict]:
    """Convert ChapterInfo list to JSON-serializable format."""
    return [asdict(ch) for ch in chapters]


def chapters_from_serializable(data: list[dict]) -> list[ChapterInfo]:
    """Reconstruct ChapterInfo list from JSON data."""
    return [
        ChapterInfo(
            number=d["number"],
            title=d["title"],
            start_page=d["start_page"],
            end_page=d["end_page"],
            chapter_name=d.get("chapter_name", ""),
            volume=d.get("volume", ""),
            number_in_volume=d.get("number_in_volume"),
            text=d.get("text", ""),
            start_anchor=d.get("start_anchor", ""),
        )
        for d in data
    ]


_ROMAN = re.compile(r"^([IVXLCDM]+)\.\s*(.+)$")
_ROMAN_VALUES = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}
# These are broken mappings in JunicodeWL only, not replacements for Telugu PDFs.
_JUNICODE = str.maketrans(
    {
        "గ": "j",
        "ఝ": "ł",
        "చ": "ą",
        "జ": "ę",
        "డ": "ż",
        "ట": "ś",
        "ఞ": "ń",
        "ఛ": "ć",
        "\uf7f3": "ó",
        "\uf73f": "?",
    }
)


def _roman_number(label: str) -> int:
    values = [_ROMAN_VALUES[c] for c in label]
    return sum(-v if i + 1 < len(values) and v < values[i + 1] else v for i, v in enumerate(values))


def _layout_lines(page):
    """Use glyph positions to restore spaces in embedded small-caps fonts."""
    legacy = any("JunicodeWL" in f[3] for f in page.get_fonts())
    lines = []
    for block in page.get_text("rawdict").get("blocks", []):
        for line in block.get("lines", []):
            output, previous, sizes = [], None, []
            for span in line.get("spans", []):
                for char in span.get("chars", []):
                    if (
                        previous
                        and output
                        and not output[-1].isspace()
                        and not char["c"].isspace()
                        and char["bbox"][0] - previous["bbox"][2] > span["size"] * 0.15
                    ):
                        output.append(" ")
                    output.append(char["c"])
                    sizes.append(span["size"])
                    previous = char
            text = "".join(output)
            if legacy:
                text = text.translate(_JUNICODE)
            lines.append((normalize_pdf_text(text), statistics.median(sizes) if sizes else 0))
    return lines


def detect_chapters_from_layout(pdf_path: str) -> list[ChapterInfo]:
    """Conservative roman-heading fallback: prominent font and ordered sequence.

    Page numbers are 1-based. Numbers are unique across the document; printed
    numbers and volume names remain available separately. Boundary-page text is
    sliced at headings, rather than assigning the entire page to one chapter.
    """
    with fitz.open(str(pdf_path)) as doc:
        pages = [_layout_lines(page) for page in doc]
    sizes = Counter()
    for lines in pages:
        for text, size in lines:
            sizes[round(size, 1)] += len(text)
    if not sizes:
        return []
    body_size = sizes.most_common(1)[0][0]
    raw_pages = ["\n".join(text for text, _ in lines) for lines in pages]
    candidates, volume = [], ""
    for page_idx, lines in enumerate(pages):
        offset = 0
        for line_idx, (text, size) in enumerate(lines):
            prominent = size >= body_size * 1.3
            if prominent and re.fullmatch(
                r"(?:TOM|VOLUME|BOOK)\s+[IVXLCDM0-9]+", text.strip(), re.I
            ):
                volume = text.strip()
            match = _ROMAN.match(text.strip()) if prominent else None
            appendix = prominent and bool(
                re.match(r"^Uzupełnienie[⁰¹²³⁴⁵⁶⁷⁸⁹]*$", text.strip(), re.I)
            )
            if match or appendix:
                title = text.strip()
                for continuation, next_size in lines[line_idx + 1 :]:
                    if abs(next_size - size) > 0.5 or _ROMAN.match(continuation.strip()):
                        break
                    title += "\n" + continuation.strip()
                title = re.sub(r"[⁰¹²³⁴⁵⁶⁷⁸⁹]+$", "", normalize_pdf_text(title)).strip()
                title = re.sub(r"\s+", " ", title)
                candidates.append(
                    (
                        page_idx + 1,
                        offset,
                        volume,
                        _roman_number(match[1]) if match else None,
                        title,
                    )
                )
            offset += len(text) + 1
    # Reject isolated roman lists and numbering jumps. A reset requires a new volume.
    previous, previous_volume, numbered = 0, None, 0
    for _, _, vol, printed, _ in candidates:
        if printed is None:
            continue
        expected = 1 if vol != previous_volume else previous + 1
        if printed != expected:
            return []
        previous, previous_volume, numbered = printed, vol, numbered + 1
    if numbered < 3:
        return []
    chapters = []
    for i, (page, offset, vol, printed, title) in enumerate(candidates):
        next_page, next_offset = (
            candidates[i + 1][:2]
            if i + 1 < len(candidates)
            else (len(raw_pages), len(raw_pages[-1]))
        )
        parts = []
        for page_nr in range(page, next_page + 1):
            content = raw_pages[page_nr - 1]
            begin = offset if page_nr == page else 0
            finish = next_offset if page_nr == next_page else len(content)
            if content[begin:finish].strip():
                parts.append(f"# Page {page_nr}\n{content[begin:finish].strip()}")
        end_page = next_page if next_offset else next_page - 1
        chapters.append(
            ChapterInfo(
                number=i + 1,
                title=title,
                start_page=page,
                end_page=end_page,
                chapter_name=title,
                volume=vol,
                number_in_volume=printed,
                text="\n\n".join(parts),
                start_anchor=raw_pages[page - 1][offset:].split("\n")[0],
            )
        )
    return chapters


def _canonical(text: str) -> str:
    return "".join(
        c
        for c in unicodedata.normalize(
            "NFKC", normalize_pdf_text(text.translate(_JUNICODE))
        ).casefold()
        if c.isalnum()
    )


def canonical_text(text: str) -> str:
    """Letters and digits only, NFKC + case-folded: compares texts that differ in layout."""
    return _canonical(text)


def chapter_page_text(chapter: ChapterInfo, page: int) -> str:
    match = re.search(rf"^# Page {page}\n(.*?)(?=^# Page \d+\n|\Z)", chapter.text, re.M | re.S)
    return match[1] if match else ""


def enrich_chunk_chapter(chunk, chapters: list[ChapterInfo]) -> None:
    """Assign by text overlap on shared pages; preserve chunk IDs and embeddings."""
    if chunk.page is None:
        return
    candidates = [c for c in chapters if c.start_page <= chunk.page <= c.end_page]
    if not candidates:
        return
    text = _canonical(chunk.text)
    scored = []
    for ch in candidates:
        page_text = chapter_page_text(ch, chunk.page)
        score = (
            (
                SequenceMatcher(None, text, _canonical(page_text), autojunk=False)
                .find_longest_match()
                .size
            )
            if page_text
            else 0
        )
        scored.append((score, ch))
    scored.sort(key=lambda pair: pair[0], reverse=True)
    if len(candidates) > 1 and scored[0][0] < 20:
        return  # Do not guess for image descriptions or unalignable OCR.
    best = scored[0][1]
    chunk.metadata.update(
        chapter_number=best.number,
        chapter_name=best.chapter_name or best.title,
        chapter_volume=best.volume,
        chapter_start_page=best.start_page,
        chapter_end_page=best.end_page,
    )
    if best.number_in_volume is not None:
        chunk.metadata["chapter_number_in_volume"] = best.number_in_volume
    related = [ch.number for score, ch in scored if score >= 40]
    if len(related) > 1:
        import json

        chunk.metadata["chapter_numbers_json"] = json.dumps(related)
