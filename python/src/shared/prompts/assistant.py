"""Polish/English prompts for ordinary RAG answers.

Each language is one text file in ``answer_templates/``:

- the part above ``---MSG---`` is the system message — fully static (no
  placeholders), so the provider's prompt cache can reuse it across requests;
- the part below is the user message, a Mustache template (see ``template.py``)
  that opens with the user prompt, carries the context blocks and repeats the
  prompt at the end.

The data for the user message is built by ``shared.answer_context``.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage

from .template import render

_TEMPLATE_DIR = Path(__file__).with_name("answer_templates")
_MESSAGE_SEPARATOR = "\n---MSG---\n"


@dataclass(frozen=True)
class AnswerPrompt:
    language: str
    system: str
    human_template: str

    def format_messages(self, data: dict) -> list[BaseMessage]:
        return [
            SystemMessage(content=self.system),
            HumanMessage(content=render(self.human_template, data).strip()),
        ]


def _strip_role_header(text: str, header: str) -> str:
    text = text.strip()
    if text.startswith(header):
        text = text[len(header) :]
    return text.strip()


def load_answer_prompt(language: str) -> AnswerPrompt:
    raw = (_TEMPLATE_DIR / f"answer_{language}.txt").read_text(encoding="utf-8")
    if raw.count(_MESSAGE_SEPARATOR) != 1:
        raise ValueError(f"answer_{language}.txt must contain exactly one ---MSG--- separator")
    system_part, human_part = raw.split(_MESSAGE_SEPARATOR)
    system = _strip_role_header(system_part, "[system]")
    if "{{" in system:
        raise ValueError(f"answer_{language}.txt: the system part must stay static (cacheable)")
    return AnswerPrompt(language, system, _strip_role_header(human_part, "[human]") + "\n")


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
