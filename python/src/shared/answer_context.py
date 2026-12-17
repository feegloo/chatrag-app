"""Data for the user message of the answer prompt (sections 6-8).

Turns retrieved rows and stored artifacts into the structured dict rendered by
``prompts/answer_message.build_user_message``:

- every block is optional - empty blocks are ``None`` and disappear from the prompt;
- files are shown by their original name with the exact link built by the
  backend (``uploaded_files``); unknown files get no link rather than a guessed one;
- a matched page is left out of "full pages" - and its fragments are flagged
  ``in_chapter`` - only when the chapter text actually kept holds that whole
  page (boundary pages and pages cut by the budget are partial);
- truncations are explicit (chapter ``truncated_after`` / ``truncated_inside``,
  ``wiki_truncated``) and the page flags are recomputed after every cut;
- actions from welcome messages join the previous actions instead of being
  repeated inside the welcome text;
- canonical image-character names are collected from the chat history.

``trim_to_budget`` shrinks the structured data (never a raw string) until the
rendered prompt fits the token budget.
"""

from __future__ import annotations

import json
import logging
import re
from copy import deepcopy
from pathlib import Path
from typing import Any

from .chapter_context import (
    ChapterSelection,
    cut_at_page_boundary,
    page_is_covered,
    page_sections,
    select_chapter,
)
from .context_budget import ContextLimits, count_tokens
from .file_names import FileResolver

logger = logging.getLogger(__name__)

_LABELS = {
    "pl": {
        "user": "Użytkownik",
        "assistant": "Odpowiedź",
        "chapter": "rozdz.",
        "unknown_language": "nieznany - rozpoznaj z tekstu",
        "assistant_cut": "… (ucięte)",
        "history_omitted": "[ucięte - pominięto najstarsze wiadomości: {n}]",
        "upload": "Plik",
    },
    "en": {
        "user": "User",
        "assistant": "Assistant",
        "chapter": "ch.",
        "unknown_language": "unknown - detect it from the text",
        "assistant_cut": "… (truncated)",
        "history_omitted": "[truncated - oldest messages omitted: {n}]",
        "upload": "File",
    },
}

_PAGE_HEADER_RE = re.compile(r"^# Page (\d+)\s*$", re.M)
_ACTION_RE = re.compile(r"\[action:([^\]]+)\]")
_LANGUAGE_TAG_RE = re.compile(r"\[language\][a-z]{2,3}\[/language\]", re.IGNORECASE)
_IMAGE_CHARACTERS_RE = re.compile(r"\[Image characters: (\[.*?\])\]")
_UNNAMED_CONVERSATION = "(unnamed conversation)"
_MAX_PREVIOUS_ACTIONS = 100
_MAX_PDF_LINKS = 30


def _labels(language: str) -> dict[str, str]:
    return _LABELS["pl" if language == "pl" else "en"]


def hnsw_score(row: dict) -> float:
    """L2 distance → score in [0, 1]: 1 = identical, 0 = maximally distant."""
    return max(0.0, 1.0 - float(row.get("distance") or 0) / 2.0)


# ── files ────────────────────────────────────────────────────────────────


def metadata_fields(meta: dict) -> list[tuple[str, Any]]:
    """Human-readable metadata fields for one file (EXIF for images, PDF info otherwise)."""
    if meta.get("file_type") == "image":
        camera = " ".join(p for p in (meta.get("camera_make"), meta.get("camera_model")) if p)
        return [
            ("Camera", camera or None),
            ("Date taken", meta.get("date_taken")),
            (
                "Dimensions",
                f"{meta.get('image_width')}x{meta.get('image_height')}"
                if meta.get("image_width")
                else None,
            ),
            ("ISO", meta.get("iso")),
            ("Exposure", meta.get("exposure_time")),
            ("F-number", meta.get("f_number")),
            ("Focal length", meta.get("focal_length")),
            ("Lens", meta.get("lens_model")),
            (
                "GPS",
                f"{meta.get('gps_latitude')}, {meta.get('gps_longitude')}"
                if meta.get("gps_latitude")
                else None,
            ),
            ("Software", meta.get("software")),
            ("Copyright", meta.get("copyright")),
            ("Artist", meta.get("artist")),
        ]
    return [
        ("Title", meta.get("title")),
        ("Author", meta.get("author")),
        ("Subject", meta.get("subject")),
        ("Created", meta.get("creation_date")),
        ("Pages", meta.get("page_count")),
    ]


def _file_type(display_name: str, meta: dict) -> str:
    ext = Path(display_name).suffix.lstrip(".").upper()
    return ext or str(meta.get("file_type") or "").upper() or "?"


def _pdf_links(meta: dict) -> str | None:
    links = meta.get("pdf_hyperlinks")
    if not isinstance(links, dict) or not links:
        return None
    pairs = list(links.items())[:_MAX_PDF_LINKS]
    return "; ".join(f"{text} → {url}" for text, url in pairs)


def file_items(
    file_metadata: dict[str, dict] | None, rows: list[dict], files: FileResolver
) -> list[dict]:
    names = list(file_metadata or {})
    names += [r["file_name"] for r in rows if r.get("file_name")]
    items: dict[str, dict] = {}
    for name in names:
        ref = files.resolve(name)
        if not ref.title or ref.title in items:
            continue
        meta = (file_metadata or {}).get(name) or (file_metadata or {}).get(ref.title) or {}
        shown = {"Author", "Pages"}
        details = [
            f"{label}: {value}"
            for label, value in metadata_fields(meta)
            if value and label not in shown and not (label == "Title" and value == ref.title)
        ]
        items[ref.title] = {
            "file_title": ref.title,
            "file_type": _file_type(ref.title, meta),
            "author": meta.get("author") or None,
            "pages": meta.get("page_count") or None,
            "file_url": ref.url,
            "metadata": " | ".join(details) or None,
            "pdf_hyperlinks": _pdf_links(meta),
        }
    return list(items.values())


# ── welcome message, wiki ────────────────────────────────────────────────


def welcome_parts(
    welcome_messages: list[str] | None, language: str
) -> tuple[str | None, list[str]]:
    """Welcome text without its action row and frontend wrappers, plus those action labels."""
    texts: list[str] = []
    actions: list[str] = []
    for message in welcome_messages or []:
        kept = []
        for line in message.splitlines():
            stripped = line.strip()
            if stripped.startswith("[action:"):
                actions.extend(_ACTION_RE.findall(stripped))
                continue
            if stripped in ("[mindmap]", "[/mindmap]"):
                continue
            kept.append(line)
        text = _LANGUAGE_TAG_RE.sub("", "\n".join(kept)).strip()
        if text:
            texts.append(text)
    if not texts:
        return None, actions
    if len(texts) == 1:
        return texts[0], actions
    label = _labels(language)["upload"]
    return "\n\n".join(f"[{label} {i}]\n{t}" for i, t in enumerate(texts, 1)), actions


def close_open_fence(text: str) -> tuple[str, bool]:
    """Close a code fence cut in half and report whether the text was truncated."""
    truncated = "_(trimmed)_" in text or "[... truncated" in text
    fences = sum(1 for line in text.splitlines() if line.strip().startswith("```"))
    if fences % 2:
        text = text.rstrip() + "\n```"
        truncated = True
    return text, truncated


# ── chapter, pages, fragments ────────────────────────────────────────────


def chapter_block(chapter: ChapterSelection | None) -> dict | None:
    if chapter is None:
        return None
    title = f"{chapter.title} ({chapter.volume})" if chapter.volume else chapter.title
    return {
        "title": title,
        "page_range": f"{chapter.start_page}-{chapter.end_page}",
        "text": chapter.text,
        "truncated_after": chapter.truncated_after,
        "truncated_inside": chapter.truncated_inside,
        "_first_page": chapter.start_page,
        "_file_name": chapter.file_name,
    }


def matched_page_texts(storage_dir: str | None, rows: list[dict]) -> list[tuple[str, int, str]]:
    """(file name, page, text) for every page referenced by a row, in document order."""
    if not storage_dir or not rows:
        return []
    raw_path = Path(storage_dir) / "_raw_text.json"
    if not raw_path.exists():
        return []
    try:
        data: dict[str, str] = json.loads(raw_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        logger.warning("Failed to read %s: %s", raw_path, error)
        return []
    needed: dict[str, set[int]] = {}
    for row in rows:
        page, name = row.get("page"), row.get("file_name")
        if page is not None and int(page) > 0 and name:
            needed.setdefault(name, set()).add(int(page))
    result: list[tuple[str, int, str]] = []
    for name, pages in needed.items():
        raw = data.get(name, "")
        headers = list(_PAGE_HEADER_RE.finditer(raw))
        texts: dict[int, str] = {}
        for i, header in enumerate(headers):
            start = header.end()
            end = headers[i + 1].start() if i + 1 < len(headers) else len(raw)
            texts[int(header[1])] = raw[start:end].strip()
        result += [(name, p, texts[p]) for p in sorted(pages) if texts.get(p)]
    return result


def page_pool(
    storage_dir: str | None, rows: list[dict], files: FileResolver
) -> list[dict]:
    """Every matched page with its text, before any chapter dedup or budget."""
    pool = []
    for name, page, text in matched_page_texts(storage_dir, rows):
        ref = files.resolve(name)
        pool.append(
            {
                "_file_name": name,
                "page": page,
                "file_title": ref.title,
                "file_url": ref.url,
                "text": text,
            }
        )
    return pool


def covered_pages(chapter: dict | None, pool: list[dict]) -> set[tuple[str, int]]:
    """Matched pages present in full in the chapter text that is actually kept."""
    if not chapter:
        return set()
    sections = page_sections(chapter["text"])
    return {
        (p["_file_name"], p["page"])
        for p in pool
        if p["_file_name"] == chapter["_file_name"]
        and p["page"] in sections
        and page_is_covered(sections[p["page"]], p["text"])
    }


def full_page_items(
    pool: list[dict], covered: set[tuple[str, int]], budget_chars: int
) -> list[dict]:
    items: list[dict] = []
    used = 0
    for page in pool:
        if (page["_file_name"], page["page"]) in covered:
            continue  # already present in full in the chapter
        if items and used + len(page["text"]) > budget_chars:
            logger.info("Full pages stopped at the %s-char budget", budget_chars)
            break
        items.append(dict(page))
        used += len(page["text"])
    return items


def fragment_items(rows: list[dict], files: FileResolver, language: str) -> list[dict]:
    labels = _labels(language)
    items = []
    for i, row in enumerate(rows, 1):
        page = row.get("page")
        number = row.get("chapter_number")
        chapter_title = row.get("chapter_name") or (
            f"{labels['chapter']} {number}" if number is not None else None
        )
        items.append(
            {
                "n": i,
                "file_title": files.resolve(row.get("file_name")).title,
                "page": page if page else None,
                "chapter_title": chapter_title,
                "in_chapter": False,
                "hnsw": f"{hnsw_score(row):.2f}",
                "cosine": (
                    f"{row['cosine_similarity']:.2f}"
                    if row.get("cosine_similarity") is not None
                    else None
                ),
                "text": (row.get("text") or "").strip(),
                "_file_name": row.get("file_name"),
                "_page": int(page) if page else None,
            }
        )
    return items


def apply_chapter_coverage(data: dict) -> None:
    """(Re)compute full pages and ``in_chapter`` flags from the chapter text kept now."""
    pool = data.get("_page_pool") or []
    covered = covered_pages(data.get("chapter"), pool)
    data["full_pages"] = _wrap(full_page_items(pool, covered, data.get("_pages_budget") or 0))
    for fragment in (data.get("fragments") or {}).get("items") or []:
        fragment["in_chapter"] = (fragment["_file_name"], fragment["_page"]) in covered


# ── history, actions, image characters ───────────────────────────────────


def history_items(
    chat_history: list[dict] | None, language: str, limits: ContextLimits
) -> list[dict]:
    labels = _labels(language)
    items: list[dict] = []
    exchange = 0
    for message in chat_history or []:
        role = message.get("role", "user")
        content = (message.get("content") or "").strip()
        if role == "user":
            exchange += 1
            label = f"{labels['user']} #{exchange}"
        else:
            label = f"{labels['assistant']} #{exchange}"
            if len(content) > limits.assistant_chars:
                content = content[: limits.assistant_chars] + "\n" + labels["assistant_cut"]
        items.append({"role": label, "time": message.get("timestamp") or None, "text": content})
    total = sum(count_tokens(item["text"]) for item in items)
    dropped = 0
    while len(items) > 1 and total > limits.history_tokens:
        total -= count_tokens(items.pop(0)["text"])
        dropped += 1
    if dropped:
        logger.warning("Chat history truncated: dropped %s oldest messages", dropped)
        items.insert(0, _omitted_item(language, dropped))
    return items


def _omitted_item(language: str, count: int) -> dict:
    text = _labels(language)["history_omitted"].format(n=count)
    return {"role": "…", "time": None, "text": text, "_omitted": count}


def image_characters(chat_history: list[dict] | None) -> str | None:
    names: list[str] = []
    for message in chat_history or []:
        for raw in _IMAGE_CHARACTERS_RE.findall(message.get("content") or ""):
            try:
                found = json.loads(raw)
            except ValueError:
                continue
            names += [str(n).strip() for n in found if str(n).strip()]
    unique = list(dict.fromkeys(names))
    return ", ".join(unique) or None


def previous_action_items(
    previous_suggested_questions: list[str] | None,
    welcome_actions: list[str],
    chat_history: list[dict] | None,
) -> list[str]:
    embedded: set[str] = set()
    for message in chat_history or []:
        embedded.update(_ACTION_RE.findall(message.get("content") or ""))
    combined = list(dict.fromkeys([*welcome_actions, *(previous_suggested_questions or [])]))
    unique = [label for label in combined if label not in embedded]
    return [f"[action:{label}]" for label in unique[-_MAX_PREVIOUS_ACTIONS:]]


# ── assembly ─────────────────────────────────────────────────────────────


def _wrap(items: list) -> dict | None:
    return {"items": items} if items else None


def build_answer_data(
    *,
    language: str,
    question: str,
    conversation_name: str | None,
    conversation_language: str,
    source_language: str | None,
    rows: list[dict],
    storage_dir: str | None,
    welcome_messages: list[str] | None,
    wiki_message: str | None,
    user_wiki_message: str | None,
    file_metadata: dict[str, dict] | None,
    chat_history: list[dict] | None,
    previous_suggested_questions: list[str] | None,
    limits: ContextLimits,
    uploaded_files: list[dict] | None = None,
) -> dict:
    labels = _labels(language)
    files = FileResolver(uploaded_files)
    try:
        chapter = select_chapter(storage_dir, rows, limits.chapter_chars)
    except (OSError, ValueError, TypeError, KeyError) as error:
        logger.warning("Failed to select chapter context: %s", error)
        chapter = None

    welcome, welcome_actions = welcome_parts(welcome_messages, language)
    wiki, wiki_truncated = close_open_fence((wiki_message or "").strip())
    no_files = not welcome_messages
    first_message = not chat_history
    if not source_language or source_language.lower().startswith("unknown"):
        source_language = labels["unknown_language"]
    if conversation_name == _UNNAMED_CONVERSATION:
        conversation_name = None

    data = {
        "user_prompt": question,
        "conversation_language": conversation_language,
        "source_language": source_language,
        "conversation_name": conversation_name or None,
        "first_reply_without_files": no_files and first_message,
        "chat_without_files": no_files and not first_message,
        "files": file_items(file_metadata, rows, files) or None,
        "image_characters": image_characters(chat_history),
        "welcome_message": welcome,
        "wiki": wiki or None,
        "wiki_truncated": bool(wiki) and wiki_truncated,
        "user_wiki": (user_wiki_message or "").strip() or None,
        "chapter": chapter_block(chapter),
        "full_pages": None,
        "fragments": _wrap(fragment_items(rows, files, language)),
        "history": _wrap(history_items(chat_history, language, limits)),
        "previous_actions": _wrap(
            previous_action_items(previous_suggested_questions, welcome_actions, chat_history)
        ),
        "_page_pool": page_pool(storage_dir, rows, files),
        "_pages_budget": limits.matched_pages_chars,
    }
    apply_chapter_coverage(data)
    return data


# ── token budget ─────────────────────────────────────────────────────────


def _shrink_chapter(data: dict) -> bool:
    chapter = data.get("chapter")
    if not chapter or len(chapter["text"]) <= 2_000:
        return False
    cut = cut_at_page_boundary(
        chapter["text"], int(len(chapter["text"]) * 0.6), chapter["_first_page"]
    )
    chapter["text"] = cut.text
    chapter["truncated_after"] = cut.complete_until
    chapter["truncated_inside"] = cut.partial_page
    # Pages cut out of the chapter are no longer "in chapter": show them as full
    # pages again and clear the flags on their fragments.
    apply_chapter_coverage(data)
    return True


def _pop_last(data: dict, key: str, keep: int) -> bool:
    block = data.get(key)
    if not block or len(block["items"]) <= keep:
        return False
    block["items"].pop()
    if not block["items"]:
        data[key] = None
    return True


def _drop_oldest_history(data: dict, language: str) -> bool:
    """Drop the oldest real message, keeping the last two and an omission note."""
    block = data.get("history")
    if not block:
        return False
    items = block["items"]
    omitted = items[0].get("_omitted", 0) if items else 0
    messages = items[1:] if omitted else items
    if len(messages) <= 2:
        return False
    block["items"] = [_omitted_item(language, omitted + 1), *messages[1:]]
    return True


def _shrink_text(data: dict, key: str, flag: str | None = None) -> bool:
    text = data.get(key)
    if not text or len(text) <= 2_000:
        return False
    text, _ = close_open_fence(text[: int(len(text) * 0.6)])
    data[key] = text
    if flag:
        data[flag] = True
    return True


def trim_to_budget(prompt, data: dict, max_tokens: int, language: str) -> dict:
    """Shrink the least valuable context until the rendered prompt fits ``max_tokens``.

    Order: chapter (cut on a page boundary, marked), full pages, fragments
    (always keeps the best one), oldest history, wiki, welcome message.
    """
    data = deepcopy(data)
    steps = (
        lambda: _shrink_chapter(data),
        lambda: _pop_last(data, "full_pages", keep=0),
        lambda: _pop_last(data, "fragments", keep=1),
        lambda: _drop_oldest_history(data, language),
        lambda: _shrink_text(data, "wiki", "wiki_truncated"),
        lambda: _shrink_text(data, "welcome_message"),
    )
    for attempt in range(500):
        messages = prompt.format_messages(data)
        tokens = count_tokens("\n".join(m.content for m in messages))
        if tokens <= max_tokens:
            if attempt:
                logger.warning(
                    "Answer prompt trimmed after %s step(s): %s tokens (budget %s)",
                    attempt, tokens, max_tokens,
                )
            return data
        if not any(step() for step in steps):
            raise ValueError(f"Prompt exceeds safe input budget ({tokens} > {max_tokens})")
    raise ValueError("Prompt could not be reduced to the safe input budget")
