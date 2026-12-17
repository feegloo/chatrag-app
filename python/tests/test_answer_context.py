"""Answer prompt data and user message: links, page coverage, flags, truncation, budget."""

import json
import unicodedata

import pytest

from shared.answer_context import (
    build_answer_data,
    close_open_fence,
    cosine_similarity,
    image_characters,
    previous_action_items,
    trim_to_budget,
    welcome_parts,
)
from shared.chapter_context import cut_at_page_boundary, page_is_covered
from shared.context_budget import LEGACY_LIMITS, count_tokens
from shared.file_names import FileResolver
from shared.prompts.answer_message import build_user_message
from shared.prompts.assistant import ANSWER_PROMPT_EN, ANSWER_PROMPT_PL, get_answer_prompt

STORED = "Lalka prus_Abcdefgh12345678.pdf"
URL = "https://chatrag-533524623308.europe-west1.run.app/api/storage/7oGhclnz27qE0gwf/Lalka%20prus.pdf"
UPLOADED = [{"original_name": "Lalka prus.pdf", "stored_name": STORED, "url": URL}]


# ── prompts ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize(("code", "expected"), [("pl", "pl"), ("pl-PL", "pl"), ("en", "en"),
                                                ("de", "en"), (None, "en")])
def test_language_selects_prompt(code, expected):
    assert get_answer_prompt(code).language == expected


@pytest.mark.parametrize("prompt", [ANSWER_PROMPT_PL, ANSWER_PROMPT_EN])
def test_system_part_is_plain_static_text(prompt):
    assert "{{" not in prompt.system
    assert prompt.system.startswith("=== 1.") and "=== 5." in prompt.system


# ── fixtures ─────────────────────────────────────────────────────────────


def _page_text(n):
    return f"Strona {n}: " + " ".join(f"słowo{n}x{i}" for i in range(60)) + "."


def _book(tmp_path):
    pages = {n: _page_text(n) for n in range(330, 340)}
    raw = "\n\n".join(f"# Page {n}\n{text}" for n, text in pages.items())
    (tmp_path / "_raw_text.json").write_text(json.dumps({STORED: raw}))
    # The chapter starts in the middle of p. 334 (that page is only partly in it).
    first = pages[334][len(pages[334]) // 2 :]
    chapter_text = "\n\n".join(
        [f"# Page 334\n{first}"] + [f"# Page {n}\n{pages[n]}" for n in range(335, 338)]
    )
    chapters = [
        {"number": 29, "title": "IX", "chapter_name": "IX. Pamiętnik starego subiekta",
         "start_page": 334, "end_page": 337, "volume": "TOM II", "text": chapter_text},
    ]
    (tmp_path / "_chapters.json").write_text(json.dumps({STORED: chapters}))
    row = {"file_name": STORED, "chapter_number": 29,
           "chapter_name": "IX. Pamiętnik starego subiekta", "distance": 0.84}
    return [
        {**row, "page": 335, "text": "Lalka"},
        {**row, "page": 334, "text": "Początek"},
        {**row, "page": 337, "text": "Koniec"},
        {"file_name": STORED, "page": 331, "chapter_number": 28, "chapter_name": "VIII",
         "distance": 0.9, "cosine_similarity": 0.51, "text": "Okno"},
    ]


def _data(tmp_path, **overrides):
    kwargs = dict(
        language="pl",
        question="Co proces o lalkę mówi o reputacji?",
        conversation_name="(unnamed conversation)",
        conversation_language="Polski (pl)",
        source_language="Polish (pl)",
        rows=_book(tmp_path),
        storage_dir=str(tmp_path),
        welcome_messages=[
            "# Lalka\n[mindmap]\nmapa\n[/mindmap]\nOpis.\n"
            "[action:Jak kończy się proces?] [action:Quiz o Prusie 🧠]"
        ],
        wiki_message="# Wiki\n```mermaid\nflowchart LR\n  A --> B\n_(trimmed)_",
        user_wiki_message="",
        file_metadata={"Lalka prus.pdf": {"author": "Bolesław Prus", "page_count": 470}},
        chat_history=[],
        previous_suggested_questions=["Jak kończy się proces?"],
        limits=LEGACY_LIMITS,
        uploaded_files=UPLOADED,
    )
    kwargs.update(overrides)
    return build_answer_data(**kwargs)


def _flags(data):
    return {f["page"]: f["in_chapter"] for f in data["fragments"]["items"]}


# ── files and links ──────────────────────────────────────────────────────


def test_files_use_original_name_and_backend_url(tmp_path):
    data = _data(tmp_path)
    assert len(data["files"]) == 1
    file = data["files"][0]
    assert file["file_title"] == "Lalka prus.pdf" and file["file_url"] == URL
    assert file["author"] == "Bolesław Prus" and file["pages"] == 470
    assert {f["file_title"] for f in data["fragments"]["items"]} == {"Lalka prus.pdf"}
    assert not any("file_url" in p for p in data["full_pages"]["items"])  # link only once


def test_unknown_files_get_no_guessed_link(tmp_path):
    data = _data(tmp_path, uploaded_files=None)
    assert data["files"][0]["file_url"] is None
    assert data["fragments"]["items"][0]["file_title"] == "Lalka prus.pdf"  # cleaned name


def test_resolver_matches_stored_and_nfd_names():
    resolver = FileResolver([{"original_name": "Żółw.pdf", "stored_name": "Żółw_Abcdefgh12345678.pdf",
                              "url": "https://x/api/storage/c/%C5%BB%C3%B3%C5%82w.pdf"}])
    nfd = unicodedata.normalize("NFD", "Żółw_Abcdefgh12345678.pdf")
    assert resolver.resolve(nfd).title == "Żółw.pdf"
    assert resolver.resolve("Inny_Abcdefgh12345678.pdf").url is None


# ── chapter coverage (pages actually present in the kept chapter text) ───


def test_only_pages_fully_in_chapter_are_deduplicated(tmp_path):
    data = _data(tmp_path)
    assert data["chapter"]["page_range"] == "334-337"
    assert data["chapter"]["title"] == "IX. Pamiętnik starego subiekta (TOM II)"
    # p. 334 is only partly in the chapter → still shown in full; 335 and 337 are not repeated.
    assert [p["page"] for p in data["full_pages"]["items"]] == [331, 334]
    assert _flags(data) == {335: True, 334: False, 337: True, 331: False}
    first = data["fragments"]["items"][0]
    assert first["cosine"] == "0.58" and data["fragments"]["items"][3]["cosine"] == "0.51"


def test_cosine_similarity_from_squared_l2_or_hybrid_value():
    # pgvector returns squared L2; for unit-length embeddings cos = 1 - d / 2.
    assert cosine_similarity({"distance": 0.84}) == pytest.approx(0.58)
    assert cosine_similarity({"distance": 0.84, "cosine_similarity": 0.61}) == 0.61


def test_page_is_covered_ignores_layout_but_not_missing_text():
    page = _page_text(5)
    assert page_is_covered(page.replace(" ", "\n"), page)
    assert not page_is_covered(page[len(page) // 2 :], page)


def test_flags_follow_the_chapter_after_it_is_cut(tmp_path):
    data = _data(tmp_path)
    rendered = ANSWER_PROMPT_PL.format_messages(data)
    full = count_tokens("\n".join(m.content for m in rendered))
    trimmed = trim_to_budget(ANSWER_PROMPT_PL, data, full - 60, "pl")
    assert trimmed["chapter"]["truncated_after"] in (335, 336)
    # p. 337 is no longer in the kept chapter text → not flagged, shown as a full page.
    assert not _flags(trimmed)[337]
    assert 337 in [p["page"] for p in trimmed["full_pages"]["items"]]
    assert _flags(data)[337]  # original left untouched


# ── truncation markers ───────────────────────────────────────────────────


def test_cut_at_page_boundary_keeps_whole_pages():
    text = "# Page 1\naaaa\n\n# Page 2\nbbbb\n\n# Page 3\ncccc"
    cut = cut_at_page_boundary(text, len(text) - 3, 1)
    assert cut.text.endswith("bbbb") and cut.complete_until == 2 and cut.partial_page is None
    assert not cut_at_page_boundary(text, 10_000, 1).truncated


def test_cut_inside_first_page_is_reported_as_partial():
    text = "# Page 7\n" + "a" * 100 + "\n\n# Page 8\nbbbb"
    cut = cut_at_page_boundary(text, 50, 7)
    assert cut.partial_page == 7 and cut.complete_until is None and len(cut.text) <= 50
    human = build_user_message(
        {"user_prompt": "q", "conversation_language": "Polski", "source_language": "pl",
         "chapter": {"title": "R", "page_range": "7-8", "text": cut.text,
                     "truncated_after": None, "truncated_inside": 7}},
        "pl",
    )
    assert "[ucięte w trakcie s. 7" in human and "[ucięte po s." not in human


def test_trim_marks_complete_page_truncation(tmp_path):
    data = _data(tmp_path)
    data["chapter"]["text"] = "\n\n".join(
        f"# Page {n}\n" + "Zdanie z rozdziału. " * 200 for n in range(334, 338)
    )
    rendered = ANSWER_PROMPT_PL.format_messages(data)
    full = count_tokens("\n".join(m.content for m in rendered))
    trimmed = trim_to_budget(ANSWER_PROMPT_PL, data, full - 1500, "pl")
    last = trimmed["chapter"]["truncated_after"]
    assert last in (334, 335, 336)
    human = ANSWER_PROMPT_PL.format_messages(trimmed)[1].content
    assert f"[ucięte po s. {last}" in human


def test_trim_raises_when_nothing_left_to_cut(tmp_path):
    with pytest.raises(ValueError):
        trim_to_budget(ANSWER_PROMPT_EN, _data(tmp_path, language="en"), 10, "en")


# ── other blocks ─────────────────────────────────────────────────────────


def test_welcome_actions_move_to_previous_actions_once(tmp_path):
    data = _data(tmp_path)
    assert "[action:" not in data["welcome_message"] and "[mindmap]" not in data["welcome_message"]
    assert data["previous_actions"]["items"] == [
        "[action:Jak kończy się proces?]",
        "[action:Quiz o Prusie 🧠]",
    ]


def test_actions_already_in_history_are_not_repeated():
    history = [{"role": "assistant", "content": "Scena. [action:Otwórz skrzynię]"}]
    assert previous_action_items(["Otwórz skrzynię", "Idź na most"], [], history) == [
        "[action:Idź na most]"
    ]


def test_image_characters_come_from_history():
    history = [
        {"role": "assistant", "content": 'Obraz.\n[Image characters: ["Wokulski", "Rzecki"]]'},
        {"role": "assistant", "content": 'Drugi.\n[Image characters: ["Rzecki", "Stawska"]]'},
    ]
    assert image_characters(history) == "Wokulski, Rzecki, Stawska"


def test_cut_wiki_fence_is_closed_and_flagged(tmp_path):
    data = _data(tmp_path)
    assert data["wiki"].rstrip().endswith("```") and data["wiki_truncated"]
    closed = "```mermaid\nA --> B\n```"
    assert close_open_fence(closed) == (closed, False)


def test_no_files_flags_and_unnamed_conversation(tmp_path):
    first = _data(tmp_path, welcome_messages=[], rows=[], file_metadata={}, uploaded_files=None)
    later = _data(tmp_path, welcome_messages=[], rows=[], file_metadata={}, uploaded_files=None,
                  chat_history=[{"role": "user", "content": "hej"}])
    assert first["first_reply_without_files"] and not first["chat_without_files"]
    assert later["chat_without_files"] and not later["first_reply_without_files"]
    assert first["conversation_name"] is None and first["files"] is None


def test_welcome_parts_numbers_several_uploads():
    text, actions = welcome_parts(["A [language]pl[/language]", "B"], "en")
    assert text == "[File 1]\nA\n\n[File 2]\nB" and actions == []


# ── user message ─────────────────────────────────────────────────────────


@pytest.mark.parametrize("prompt", [ANSWER_PROMPT_PL, ANSWER_PROMPT_EN])
def test_user_message_order_links_and_empty_blocks(tmp_path, prompt):
    data = _data(tmp_path, language=prompt.language)
    _, human = (m.content for m in prompt.format_messages(data))
    ending = "reputacji?”" if prompt.language == "pl" else 'reputacji?"'
    assert human.startswith("=== 6.") and human.rstrip().endswith(ending)
    pl = prompt.language == "pl"
    markers = ["=== 6.", "=== 7.", "== Dopasowane" if pl else "== Matched",
               "== Pełne strony" if pl else "== Full pages", "== Pełny rozdział" if pl else "== Full chapter",
               "== Plik" if pl else "== File", "== Wiki ==", "=== 8."]
    order = [human.index(marker) for marker in markers]
    assert order == sorted(order)  # prompt, then fragments, pages, chapter, file, the rest
    assert "== Mapa wiedzy" not in human and "== User knowledge" not in human
    assert "[source:1] Lalka prus.pdf" in human and "cosine similarity 0.58" in human
    assert human.count(URL) == 1 and "#page=" not in human and STORED not in human
    assert "Linki w dokumencie" not in human and "Links in the document" not in human
    assert ("w rozdziale" if prompt.language == "pl" else "in chapter") in human
    assert "_file_name" not in human and "None" not in human


def test_user_message_inserts_values_verbatim():
    value = 'W{{Warszawa}} <b>bold</b> & "quotes" {x}'
    human = build_user_message(
        {"user_prompt": value, "conversation_language": "English", "source_language": "en"}, "en"
    )
    assert human.count(value) == 2 and "=== 7. CONTEXT ===" in human
