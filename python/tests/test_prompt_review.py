"""Local upload and answer-chain regressions with captured model inputs, no paid calls."""

import pytest
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda

from shared import describe, rag
from shared.context_budget import count_tokens
from shared.prompts.assistant import (
    ANSWER_PROMPT_EN,
    ANSWER_PROMPT_PL,
    ANSWER_SYSTEM_EN,
    ANSWER_SYSTEM_PL,
    get_answer_prompt,
)
from shared.prompts.welcome import WELCOME_SYSTEM_EN, WELCOME_SYSTEM_PL


@pytest.mark.parametrize("code", ["pl", "pl-PL", "pl_PL"])
def test_polish_prompt_selected(code):
    assert get_answer_prompt(code) is ANSWER_PROMPT_PL


def test_language_variants_have_same_context_contract_and_stay_compact():
    assert ANSWER_PROMPT_PL.input_variables == ANSWER_PROMPT_EN.input_variables
    assert count_tokens(ANSWER_SYSTEM_PL) < 4500
    assert count_tokens(ANSWER_SYSTEM_EN) < 3000
    assert count_tokens(WELCOME_SYSTEM_PL) < 3500
    assert count_tokens(WELCOME_SYSTEM_EN) < 2500
    for system in (ANSWER_SYSTEM_PL, ANSWER_SYSTEM_EN):
        for marker in ("[action:", "[source:N]", "[poem]", "[quote]", "[upload]", "🎨", "🤓"):
            assert marker in system
    assert "trzy warstwy" in ANSWER_SYSTEM_PL
    assert "three layers" in ANSWER_SYSTEM_EN
    assert "NEVER repeat" not in ANSWER_SYSTEM_EN
    assert "wewnętrznego rejestru" in ANSWER_SYSTEM_PL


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
    assert messages[0].content.startswith("Odpowiadasz" if language == "pl" else "You answer")
    assert (
        ("niewybrany" in messages[0].content.lower())
        if language == "pl"
        else ("unselected" in messages[0].content)
    )
    human = messages[1].content
    assert action in human and "chest remains sealed" in human
    assert "bridge was inspected" in human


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
    assert captured[0][0].content.startswith("Odpowiadasz")


def test_creative_style_priority_reaches_both_language_system_prompts():
    # Guard the actual compiled prompt, not only an unused rule constant.
    for system, heading in [(ANSWER_SYSTEM_PL, "STYL AUTORA"),
                            (ANSWER_SYSTEM_EN, "AUTHORIAL STYLE")]:
        assert heading in system
        assert "Prus" in system
        assert "Stephen King" in system
    assert "w całej scenie" in ANSWER_SYSTEM_PL
    assert "throughout the scene" in ANSWER_SYSTEM_EN
    assert "autorów żyjących" in ANSWER_SYSTEM_PL
    assert "living authors" in ANSWER_SYSTEM_EN
    assert "open branches" in ANSWER_SYSTEM_EN
