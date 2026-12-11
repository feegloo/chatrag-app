"""Exercise model-sized limits and preservation of long-running fiction history."""

from types import SimpleNamespace

import pytest
from langchain_core.prompts import ChatPromptTemplate

from shared.context_budget import (
    GPT_62_LIMITS,
    LEGACY_LIMITS,
    count_tokens,
    format_chat_history,
    get_context_limits,
    trim_prompt_to_budget,
)


def test_model_profile_and_legacy_fallback(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    for model in ("gpt-6.2-sol", "gpt-6.2-astra", "gpt-6.2-sol-2026-12-01"):
        monkeypatch.setenv("OPENAI_CHAT_MODEL", model)
        assert get_context_limits() == GPT_62_LIMITS
    monkeypatch.setenv("OPENAI_CHAT_MODEL", "gpt-4.1")
    assert get_context_limits() == LEGACY_LIMITS
    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    monkeypatch.setenv("OPENAI_CHAT_MODEL", "gpt-6.2-sol")
    assert get_context_limits() == LEGACY_LIMITS
    assert GPT_62_LIMITS.prompt_tokens < 922_000
    assert GPT_62_LIMITS.history_tokens < GPT_62_LIMITS.prompt_tokens


def test_200_episodes_keep_their_endings(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_CHAT_MODEL", "gpt-6.2-sol")
    history = []
    for number in range(200):
        history += [
            {"role": "user", "content": f"Napisz odcinek {number}"},
            {
                "role": "assistant",
                "content": f"ODCINEK-{number}: "
                + "Węgiełek wrócił do młyna i przyjrzał się uszkodzonej grobli. " * 60
                + f" KONIEC-{number}",
            },
        ]
    result = format_chat_history(history)
    assert "omitted" not in result and "(truncated)" not in result
    assert all(f"KONIEC-{i}" in result for i in range(200))
    assert count_tokens(result) < GPT_62_LIMITS.history_tokens


def test_new_per_answer_safety_cap(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_CHAT_MODEL", "gpt-6.2-sol")
    result = format_chat_history([{"role": "assistant", "content": "x" * 120_001 + "END"}])
    assert "(truncated)" in result and "END" not in result


def test_budget_guard_preserves_wiki_and_latest_messages():
    prompt = ChatPromptTemplate.from_messages(
        [
            ("system", "Wiki: {wiki_message}\n{chapter_context}"),
            ("human", "{chat_history}\n{question}"),
        ]
    )
    variables = {
        "wiki_message": "WIKI-CONTROL: Alder Dock, INDIGO-427",
        "chapter_context": "large source " * 2000,
        "chat_history": "Recent conversation stays intact",
        "question": "Continue",
    }
    result = trim_prompt_to_budget(variables, prompt, max_tokens=1500)
    assert result["wiki_message"] == variables["wiki_message"]
    assert result["chat_history"] == variables["chat_history"]
    text = "\n".join(m.content for m in prompt.format_messages(**result))
    assert count_tokens(text) <= 1500


def test_impossible_budget_never_calls_model_with_oversize_prompt():
    class FixedPrompt:
        def format_messages(self, **kwargs):
            return [SimpleNamespace(content="untrimmed " * 200)]

    with pytest.raises(ValueError, match="safe input budget"):
        trim_prompt_to_budget({}, FixedPrompt(), max_tokens=20)
