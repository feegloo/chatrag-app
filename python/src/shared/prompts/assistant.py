"""Polish/English prompts for ordinary RAG answers.

- System message (sections 1–5): plain text in ``answer_system/{pl,en}.txt``.
  It has no placeholders, so the provider's prompt cache can reuse it across
  requests, and it can be read and edited like a normal document.
- User message (sections 6–8): assembled in Python by
  ``answer_message.build_user_message`` from the data built by
  ``shared.answer_context``. It opens with the user prompt, carries the context
  blocks and repeats the prompt at the end.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage

from .answer_message import build_user_message

_SYSTEM_DIR = Path(__file__).with_name("answer_system")


@dataclass(frozen=True)
class AnswerPrompt:
    language: str
    system: str

    def user_message(self, data: dict) -> str:
        return build_user_message(data, self.language)

    def format_messages(self, data: dict) -> list[BaseMessage]:
        return [
            SystemMessage(content=self.system),
            HumanMessage(content=self.user_message(data).strip()),
        ]


def load_answer_prompt(language: str) -> AnswerPrompt:
    system = (_SYSTEM_DIR / f"{language}.txt").read_text(encoding="utf-8").strip()
    return AnswerPrompt(language, system)


ANSWER_PROMPT_PL = load_answer_prompt("pl")
ANSWER_PROMPT_EN = load_answer_prompt("en")
ANSWER_SYSTEM_PL = ANSWER_PROMPT_PL.system
ANSWER_SYSTEM_EN = ANSWER_PROMPT_EN.system


def get_answer_prompt(language_code: str | None = None) -> AnswerPrompt:
    """Polish prompt for Polish conversations, English for every other language.

    The conversation language itself is passed in the data, so an English prompt
    still answers in German, Spanish etc.
    """
    code = (language_code or "").lower().replace("_", "-").split("-")[0]
    return ANSWER_PROMPT_PL if code == "pl" else ANSWER_PROMPT_EN
