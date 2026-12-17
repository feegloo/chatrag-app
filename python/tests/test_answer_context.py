"""Answer prompt data: template rendering, dedup, flags, truncation markers, budget."""

import json

import pytest

from shared.answer_context import (
    build_answer_data,
    close_open_fence,
    image_characters,
    previous_action_items,
    trim_to_budget,
    welcome_parts,
)
from shared.chapter_context import cut_at_page_boundary
from shared.context_budget import LEGACY_LIMITS, count_tokens
from shared.file_names import public_file_url
from shared.prompts.assistant import ANSWER_PROMPT_EN, ANSWER_PROMPT_PL, get_answer_prompt
from shared.prompts.template import TemplateError, render

# ── template renderer ────────────────────────────────────────────────────


def test_render_sections_lists_and_inverted():
    tpl = "{{#items}}- {{.}}\n{{/items}}{{^empty}}none{{/empty}}{{#obj}}{{name}}{{/obj}}"
    assert render(tpl, {"items": ["a", "b"], "obj": {"name": "X"}}) == "- a\n- b\nnoneX"


def test_render_drops_standalone_section_lines_and_skips_empty_blocks():
    tpl = "A\n{{#block}}\n== Block ==\n{{text}}\n{{/block}}\nB\n"
    assert render(tpl, {"block": None}) == "A\nB\n"
    assert render(tpl, {"block": {"text": "t"}}) == "A\n== Block ==\nt\nB\n"


def test_render_inserts_values_verbatim():
    value = 'W{{Warszawa}} <b>bold</b> & "quotes"'
    assert render("{{v}}", {"v": value}) == value


def test_render_rejects_unbalanced_sections():
    with pytest.raises(TemplateError):
        render("{{#a}}x", {})


# ── prompts ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize(("code", "expected"), [("pl", "pl"), ("pl-PL", "pl"), ("en", "en"),
                                                ("de", "en"), (None, "en")])
def test_language_selects_prompt(code, expected):
    assert get_answer_prompt(code).language == expected


# ── fixtures ─────────────────────────────────────────────────────────────


def _book(tmp_path):
    pages = {n: f"Treść strony {n}." for n in range(330, 340)}
    raw = "\n\n".join(f"# Page {n}\n{text}" for n, text in pages.items())
    (tmp_path / "_raw_text.json").write_text(json.dumps({"Lalka_Abcdefgh12345678.pdf": raw}))
    chapter_text = "\n\n".join(f"# Page {n}\n{pages[n]}" for n in range(334, 338))
    chapters = [
        {"number": 29, "title": "IX", "chapter_name": "IX. Pamiętnik starego subiekta",
         "start_page": 334, "end_page": 337, "volume": "TOM II", "text": chapter_text},
    ]
    (tmp_path / "_chapters.json").write_text(
        json.dumps({"Lalka_Abcdefgh12345678.pdf": chapters})
    )
    rows = [
        {"file_name": "Lalka_Abcdefgh12345678.pdf", "page": 335, "chapter_number": 29,
         "chapter_name": "IX. Pamiętnik starego subiekta", "distance": 0.84, "text": "Lalka"},
        {"file_name": "Lalka_Abcdefgh12345678.pdf", "page": 331, "chapter_number": 28,
         "chapter_name": "VIII", "distance": 0.9, "cosine_similarity": 0.51, "text": "Okno"},
    ]
    return rows


def _data(tmp_path, **overrides):
    kwargs = dict(
        language="pl",
        question="Co proces o lalkę mówi o reputacji?",
        conversation_id="7oGhclnz27qE0gwf",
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
        file_metadata={
            "Lalka_Abcdefgh12345678.pdf": {"author": "Bolesław Prus", "page_count": 470}
        },
        chat_history=[],
        previous_suggested_questions=["Jak kończy się proces?"],
        limits=LEGACY_LIMITS,
    )
    kwargs.update(overrides)
    return build_answer_data(**kwargs)


# ── data assembly ────────────────────────────────────────────────────────


def test_pages_inside_chapter_are_not_repeated_and_fragments_are_flagged(tmp_path):
    data = _data(tmp_path)
    assert data["chapter"]["page_range"] == "334–337"
    assert data["chapter"]["title"] == "IX. Pamiętnik starego subiekta (TOM II)"
    assert [p["page"] for p in data["full_pages"]["items"]] == [331]
    first, second = data["fragments"]["items"]
    assert first["in_chapter"] and not second["in_chapter"]
    assert first["file_title"] == "Lalka.pdf" and first["hnsw"] == "0.58"
    assert second["cosine"] == "0.51" and first["cosine"] is None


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


def test_file_link_needs_public_base_url(tmp_path, monkeypatch):
    monkeypatch.delenv("PUBLIC_BASE_URL", raising=False)
    assert _data(tmp_path)["files"][0]["file_url"] is None
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://chatrag.example.run.app/")
    data = _data(tmp_path)
    assert data["files"][0]["file_url"] == (
        "https://chatrag.example.run.app/api/storage/7oGhclnz27qE0gwf/Lalka.pdf"
    )
    assert public_file_url("abc", "Lalka prus.pdf").endswith("/abc/Lalka%20prus.pdf")


def test_cut_wiki_fence_is_closed_and_flagged(tmp_path):
    data = _data(tmp_path)
    assert data["wiki"].rstrip().endswith("```") and data["wiki_truncated"]
    closed = "```mermaid\nA --> B\n```"
    assert close_open_fence(closed) == (closed, False)


def test_no_files_flags_and_unnamed_conversation(tmp_path):
    first = _data(tmp_path, welcome_messages=[], rows=[], file_metadata={})
    later = _data(tmp_path, welcome_messages=[], rows=[], file_metadata={},
                  chat_history=[{"role": "user", "content": "hej"}])
    assert first["first_reply_without_files"] and not first["chat_without_files"]
    assert later["chat_without_files"] and not later["first_reply_without_files"]
    assert first["conversation_name"] is None


def test_welcome_parts_numbers_several_uploads():
    text, actions = welcome_parts(["A [language]pl[/language]", "B"], "en")
    assert text == "[File 1]\nA\n\n[File 2]\nB" and actions == []


# ── rendering ────────────────────────────────────────────────────────────


@pytest.mark.parametrize("prompt", [ANSWER_PROMPT_PL, ANSWER_PROMPT_EN])
def test_rendered_user_message_order_and_empty_blocks(tmp_path, prompt):
    data = _data(tmp_path, language=prompt.language)
    system, human = (m.content for m in prompt.format_messages(data))
    assert "{{" not in system
    ending = "reputacji?”" if prompt.language == "pl" else 'reputacji?"'
    assert human.startswith("=== 6.") and human.rstrip().endswith(ending)
    order = [human.index(marker) for marker in ("=== 6.", "=== 7.", "== Wiki ==", "=== 8.")]
    assert order == sorted(order)
    assert "== Mapa wiedzy" not in human and "== User knowledge" not in human
    assert "[source:1] Lalka.pdf" in human
    assert ("w rozdziale" if prompt.language == "pl" else "in chapter") in human


# ── budget ───────────────────────────────────────────────────────────────


def test_cut_at_page_boundary_keeps_whole_pages():
    text = "# Page 1\naaaa\n\n# Page 2\nbbbb\n\n# Page 3\ncccc"
    kept, last = cut_at_page_boundary(text, len(text) - 3, 1)
    assert kept.endswith("bbbb") and last == 2
    assert cut_at_page_boundary(text, 10_000, 1) == (text, None)


def test_trim_marks_chapter_truncation(tmp_path):
    long_pages = "\n\n".join(
        f"# Page {n}\n" + "Zdanie z rozdziału. " * 200 for n in range(334, 338)
    )
    data = _data(tmp_path)
    data["chapter"]["text"] = long_pages
    rendered = ANSWER_PROMPT_PL.format_messages(data)
    full = count_tokens("\n".join(m.content for m in rendered))
    trimmed = trim_to_budget(ANSWER_PROMPT_PL, data, full - 1500, "pl")
    assert trimmed["chapter"]["truncated_after"] in (334, 335, 336)
    human = ANSWER_PROMPT_PL.format_messages(trimmed)[1].content
    assert f"[ucięte po s. {trimmed['chapter']['truncated_after']}" in human
    assert data["chapter"]["truncated_after"] is None  # original left untouched


def test_trim_raises_when_nothing_left_to_cut(tmp_path):
    with pytest.raises(ValueError):
        trim_to_budget(ANSWER_PROMPT_EN, _data(tmp_path, language="en"), 10, "en")
