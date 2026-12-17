"""Local upload and answer-chain regressions with captured model inputs, no paid calls."""

import pytest
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda

from shared import describe, rag
from shared.context_budget import count_tokens
from shared.prompts.answer_message import TEXTS
from shared.prompts.assistant import (
    ANSWER_PROMPT_PL,
    ANSWER_SYSTEM_EN,
    ANSWER_SYSTEM_PL,
    get_answer_prompt,
)
from shared.prompts.welcome import WELCOME_SYSTEM_EN, WELCOME_SYSTEM_PL


@pytest.mark.parametrize("code", ["pl", "pl-PL", "pl_PL"])
def test_polish_prompt_selected(code):
    assert get_answer_prompt(code) is ANSWER_PROMPT_PL


def test_language_variants_share_message_contract_and_cacheable_system():
    # Both languages define the same user-message labels; the system part is
    # plain static text, so the provider's prompt cache can reuse it across requests.
    assert set(TEXTS["pl"]) == set(TEXTS["en"])
    assert "{{" not in ANSWER_SYSTEM_PL and "{{" not in ANSWER_SYSTEM_EN
    # Guard against unbounded growth (the full rule set and its examples are intentional).
    assert count_tokens(ANSWER_SYSTEM_PL) < 20000
    assert count_tokens(ANSWER_SYSTEM_EN) < 13000
    assert count_tokens(WELCOME_SYSTEM_PL) < 3500
    assert count_tokens(WELCOME_SYSTEM_EN) < 2500
    for system in (ANSWER_SYSTEM_PL, ANSWER_SYSTEM_EN):
        for marker in (
            "[action:", "[source:N]", "[poem]", "[quote]", "[upload]", "🎨", "🤓", "☝️",
            "|characters:", "#page=N",
        ):
            assert marker in system
    assert "trzy warstwy" in ANSWER_SYSTEM_PL
    assert "three layers" in ANSWER_SYSTEM_EN
    assert "NEVER repeat" not in ANSWER_SYSTEM_EN
    assert "wewnętrznego rejestru" in ANSWER_SYSTEM_PL
    # Author examples make "style" concrete: a deceased author (faithful craft)
    # and a living one (broad traits only).
    for system in (ANSWER_SYSTEM_PL, ANSWER_SYSTEM_EN):
        assert "Prus" in system and "Stephen King" in system and "Jack Torrance" in system


@pytest.mark.parametrize("language", ["pl", "en"])
def test_real_txt_upload_goes_through_welcome_then_answer_with_open_branch(
    monkeypatch, tmp_path, language
):
    fixture = tmp_path / "Alder-Dock.txt"
    fixture.write_text(
        "Alder Dock is a fictional harbour. Węgiełek repairs a mill gate. "
        "INDIGO-427 marks a sealed chest. The chest has not been opened."
    )
    captured = []
    action = "Otwórz skrzynię INDIGO-427" if language == "pl" else "Open the INDIGO-427 chest"
    welcome_output = (
        "# Alder Dock\nOpis materiału."
        if language == "pl"
        else "# Alder Dock\nDocument description."
    )
    welcome_output += f"\n[action:{action} ✏️]"

    def welcome_model(prompt):
        captured.append(prompt.to_messages())
        return AIMessage(content=welcome_output)

    monkeypatch.setattr(describe, "get_llm", lambda: RunnableLambda(welcome_model))
    result = describe.describe_documents(
        [{"file_path": str(fixture), "file_name": fixture.name, "text": fixture.read_text()}],
        [],
        language="en",
        user_language="pl-PL" if language == "pl" else "en",
        file_metadata={fixture.name: {"page_count": 1}},
        file_names=[fixture.name],
    )
    system = captured[-1][0].content
    assert ("POWITANIE PO UPLOADZIE" if language == "pl" else "UPLOAD WELCOME") in system
    assert ("Temat{{Temat}}" if language == "pl" else "Theme{{Theme}}") in system
    assert "INDIGO-427" in "\n".join(m.content for m in captured[-1])

    def answer_model(prompt):
        captured.append(prompt.to_messages())
        return AIMessage(content="# Control scene\nA closed chest remains closed.")

    monkeypatch.setattr(rag, "get_llm", lambda: RunnableLambda(answer_model))
    monkeypatch.setattr(rag, "query_chunks", lambda *args, **kwargs: [])
    monkeypatch.setattr(
        rag,
        "traced_llm_call",
        lambda *, chain, params, **kwargs: (chain.invoke(params).content, {}),
    )
    # First select a different branch, then explicitly return to the offered chest idea.
    history = [
        {"role": "user", "content": "Continue at the mill"},
        {
            "role": "assistant",
            "content": f"The gate was repaired; chest still sealed. [action:{action} ✏️]",
        },
        {"role": "user", "content": "Write about the bridge instead"},
        {"role": "assistant", "content": "The bridge was inspected. The chest remained sealed."},
    ]
    rag.answer_with_citations(
        collection_name="local-fixture",
        conversation_id="local-fixture",
        question="Wróć do pomysłu ze skrzynią" if language == "pl" else "Return to the chest idea",
        conversation_language_code=language,
        conversation_language_name="Polski" if language == "pl" else "English",
        chat_history=history,
        welcome_messages=[result["welcome_message"]],
        wiki_message="INDIGO-427: chest remains sealed.",
        previous_suggested_questions=[action + " ✏️"],
    )
    messages = captured[-1]
    assert messages[0].content.startswith(
        "=== 1. ROLA I CEL" if language == "pl" else "=== 1. ROLE AND GOAL"
    )
    assert (
        ("niewybrany" in messages[0].content.lower())
        if language == "pl"
        else ("not chosen" in messages[0].content)
    )
    human = messages[1].content
    assert action in human and "chest remains sealed" in human
    assert "bridge was inspected" in human
    # The user prompt opens and closes the user message.
    question = "Wróć do pomysłu ze skrzynią" if language == "pl" else "Return to the chest idea"
    assert human.startswith("=== 7.") and question in human.split("=== 8.")[0]
    assert human.rstrip().endswith(f"„{question}”" if language == "pl" else f'"{question}"')


def test_supplementary_actions_do_not_duplicate_history():
    text = rag._format_previous_suggested_questions(
        ["Open chest", "Visit tower"],
        [{"role": "assistant", "content": "Story [action:Open chest]"}],
    )
    assert "Open chest" not in text and "Visit tower" in text


def test_language_detected_before_ordinary_prompt_selection(monkeypatch):
    captured = []
    monkeypatch.setattr(rag, "_detect_language", lambda text: "pl")
    monkeypatch.setattr(rag, "query_chunks", lambda *args, **kwargs: [])
    monkeypatch.setattr(
        rag,
        "get_llm",
        lambda: RunnableLambda(
            lambda p: captured.append(p.to_messages()) or AIMessage(content="Próba")
        ),
    )
    monkeypatch.setattr(
        rag,
        "traced_llm_call",
        lambda *, chain, params, **kwargs: (chain.invoke(params).content, {}),
    )
    rag.answer_with_citations(
        collection_name="local", conversation_id="local", question="Kontynuuj opowieść"
    )
    assert captured[0][0].content.startswith("=== 1. ROLA I CEL")


def test_creative_style_priority_reaches_both_language_system_prompts():
    # Guard the actual compiled prompt, not only an unused rule constant.
    for system, heading in [(ANSWER_SYSTEM_PL, "Głos autora - zasada nadrzędna"),
                            (ANSWER_SYSTEM_EN, "The author's voice is the top rule")]:
        assert heading in system
        assert "Prus" in system
    assert "w całej scenie" in ANSWER_SYSTEM_PL
    assert "throughout the scene" in ANSWER_SYSTEM_EN
    assert "autorów żyjących" in ANSWER_SYSTEM_PL.lower()
    assert "living authors" in ANSWER_SYSTEM_EN
    assert "pastisz" in ANSWER_SYSTEM_PL and "pastiche" in ANSWER_SYSTEM_EN
    assert "open branches" in ANSWER_SYSTEM_EN


def test_dashes_are_plain_hyphens_in_prompt_and_dialogue_rule():
    # Models mirror the prompt's own punctuation, so the prompt never contains an
    # em dash (U+2014) or en dash (U+2013), not even when naming them in the rule.
    from shared.prompts.answer_message import TEXTS

    texts = [ANSWER_SYSTEM_PL, ANSWER_SYSTEM_EN, *TEXTS["pl"].values(), *TEXTS["en"].values()]
    assert not [t for t in texts if "\u2014" in t or "\u2013" in t]
    assert "U+2014" in ANSWER_SYSTEM_PL and "U+2014" in ANSWER_SYSTEM_EN
    for system in (ANSWER_SYSTEM_PL, ANSWER_SYSTEM_EN):
        assert "  - Tu nie można wchodzić." in system  # dialogue example starts with "- "


@pytest.mark.parametrize("language", ["pl", "en"])
def test_section_numbers_and_block_letters_match_the_message(language):
    """The model navigates by numbers and letters, so they must agree everywhere."""
    import re

    from shared.prompts.answer_message import build_user_message
    from shared.prompts.assistant import get_answer_prompt

    prompt = get_answer_prompt(language)
    system = prompt.system
    assert [int(n) for n in re.findall(r"^=== (\d+)\. ", system, re.M)] == [1, 2, 3, 4, 5, 6]
    for ref in re.findall(r"(?:sekcj\w+|sections?) (\d+)", system, re.I):
        assert 1 <= int(ref) <= 9

    legend = system[system.index("=== 2.") : system.index("=== 3.")]
    letters = re.findall(r"^([a-j])\) ([^-]+?) - ", legend, re.M)
    assert [letter for letter, _ in letters] == list("abcdefghij")

    one = {"text": "x"}
    data = {
        "user_prompt": "Q", "conversation_language": "Polski", "source_language": "pl",
        "welcome_message": "w", "wiki": "k", "user_wiki": "u", "image_characters": "c",
        "fragments": {"items": [{"n": 1, "file_title": "f.pdf", "cosine": "0.50", **one}]},
        "full_pages": {"items": [{"page": 1, "file_title": "f.pdf", **one}]},
        "chapter": {"title": "R", "page_range": "1-2", **one},
        "files": [{"file_title": "f.pdf", "file_type": "PDF"}],
        "history": {"items": [{"role": "user", **one}]},
        "previous_actions": {"items": ["[action:A]"]},
    }
    human = build_user_message(data, language)
    assert [int(n) for n in re.findall(r"^=== (\d+)\. ", human, re.M)] == [7, 8, 9]
    headers = re.findall(r"^== ([a-j])\) (.+?)(?: \(|:| ==)", human, re.M)
    assert [letter for letter, _ in headers] == list("abcdefghij")
    for (letter, header), (legend_letter, legend_name) in zip(headers, letters, strict=True):
        assert letter == legend_letter
        assert header.lower().startswith(legend_name.split(" (")[0].lower()), (header, legend_name)
