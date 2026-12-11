"""Model-aware prompt limits and existing history/budget guards, without API calls."""

import logging
from dataclasses import dataclass

from .config import get_settings

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ContextLimits:
    prompt_tokens: int
    history_tokens: int
    assistant_chars: int
    chapter_chars: int
    matched_pages_chars: int


LEGACY_LIMITS = ContextLimits(255_000, 30_000, 3_000, 60_000, 40_000)
# Sol/Astra: 922k input + 128k output within a 1.05M context window.
# Leave 72k input headroom for tokenizer estimates and multimodal overhead.
GPT_62_LIMITS = ContextLimits(850_000, 650_000, 120_000, 240_000, 160_000)


def get_context_limits() -> ContextLimits:
    settings = get_settings()
    if settings.llm_provider == "openai" and settings.openai_chat_model.startswith(
        ("gpt-6.2-sol", "gpt-6.2-astra")
    ):
        return GPT_62_LIMITS
    return LEGACY_LIMITS


# Separator used between formatted messages in chat history
_HISTORY_SEP = "\n\n---\n\n"

# Lazy-loaded tiktoken encoder (cl100k_base works well for OpenAI models)
_tiktoken_enc = None


def count_tokens(text: str) -> int:
    """Estimate token count using tiktoken cl100k_base encoding."""
    global _tiktoken_enc
    if _tiktoken_enc is None:
        import tiktoken

        _tiktoken_enc = tiktoken.get_encoding("cl100k_base")
    return len(_tiktoken_enc.encode(text, disallowed_special=()))


def format_chat_history(chat_history: list[dict] | None) -> str:
    """Format the full conversation history into a structured string for the prompt.

    Each message is labeled with role (User Question / Assistant Answer) and
    timestamp when available, so the model can clearly distinguish exchanges.

    When total tokens exceed limits.history_tokens, the oldest exchanges
    are dropped (keeping the most recent ones) to stay within budget.
    """
    limits = get_context_limits()
    if not chat_history:
        return "(no previous conversation)"
    parts = []
    exchange_num = 0
    for msg in chat_history:
        role = msg.get("role", "user")
        content = msg.get("content", "")
        timestamp = msg.get("timestamp", "")

        if role == "user":
            exchange_num += 1
            label = f"[User Question #{exchange_num}]"
        else:
            label = f"[Assistant Answer #{exchange_num}]"

        if timestamp:
            label += f" ({timestamp})"

        # Truncate very long assistant answers to keep total context reasonable
        if role == "assistant" and len(content) > limits.assistant_chars:
            content = content[: limits.assistant_chars] + "\n... (truncated)"

        parts.append(f"{label}\n{content}")

    # Token-aware truncation: drop oldest exchanges when history exceeds budget.
    # We work backwards (most recent first) and keep exchanges that fit.
    total_tokens = count_tokens(_HISTORY_SEP.join(parts))
    if total_tokens > limits.history_tokens:
        kept: list[str] = []
        running_tokens = 0
        for part in reversed(parts):
            part_tokens = count_tokens(part) + count_tokens(_HISTORY_SEP)
            if running_tokens + part_tokens > limits.history_tokens:
                break
            kept.append(part)
            running_tokens += part_tokens
        kept.reverse()
        dropped = len(parts) - len(kept)
        logger.warning(
            f"✂️ Chat history truncated: dropped {dropped} oldest messages "
            f"({total_tokens} tokens → ~{running_tokens} tokens, "
            f"budget={limits.history_tokens})"
        )
        prefix = f"[... {dropped} earlier messages omitted to fit context window ...]\n\n"
        return prefix + _HISTORY_SEP.join(kept)

    return _HISTORY_SEP.join(parts)


def trim_prompt_to_budget(
    prompt_vars: dict,
    prompt,
    max_tokens: int | None = None,
) -> dict:
    """Ensure the rendered prompt stays within the per-request token budget.

    Sections are trimmed in order of decreasing size impact:
      chapter_context → matched_pages → context (source chunks)
    Each trimming pass cuts the offending section to 60 % of its current
    length until the budget is met or nothing more can be cut.
    """
    if max_tokens is None:
        max_tokens = get_context_limits().prompt_tokens
    _TRIM_SENTINELS = frozenset(
        {
            "(no chapter structure detected)",
            "(no full page text available)",
            "(no matching sources found)",
            "(matched sources have no page numbers)",
            "(could not extract full page text)",
            "(error extracting page text)",
        }
    )

    vars_copy = dict(prompt_vars)

    for attempt in range(64):
        rendered_messages = prompt.format_messages(**vars_copy)
        full_text = "\n".join(m.content for m in rendered_messages)
        total_tokens = count_tokens(full_text)

        if total_tokens <= max_tokens:
            if attempt > 0:
                logger.warning(
                    f"✂️ Prompt trimmed after {attempt} reduction(s): "
                    f"{total_tokens:,} tokens (budget={max_tokens:,})"
                )
            # Warn if approaching the limit (>85% of budget)
            if total_tokens > max_tokens * 0.85:
                logger.warning(
                    f"⚠️ Prompt is large and approaching token budget: "
                    f"{total_tokens:,} / {max_tokens:,} tokens "
                    f"({total_tokens * 100 // max_tokens}%)"
                )
            return vars_copy

        logger.warning(
            f"⚠️ Prompt too large: {total_tokens:,} tokens "
            f"(budget={max_tokens:,}), trimming (attempt {attempt + 1})"
        )

        trimmed = False
        for key in ("chapter_context", "matched_pages", "context", "chat_history"):
            val = vars_copy.get(key, "")
            if not val or val in _TRIM_SENTINELS:
                continue
            new_len = max(500, int(len(val) * 0.6))
            if new_len < len(val):
                if key == "chat_history":
                    # Keep newest complete messages when the final guard needs more room.
                    parts = val.split(_HISTORY_SEP)
                    while len(parts) > 1 and len(_HISTORY_SEP.join(parts)) > new_len:
                        parts.pop(0)
                    reduced = _HISTORY_SEP.join(parts)
                    if len(reduced) >= len(val):
                        continue
                    vars_copy[key] = "[... earlier history omitted ...]\n" + reduced
                else:
                    vars_copy[key] = val[:new_len] + "\n\n[... trimmed to fit token budget]"
                trimmed = True
                break

        if not trimmed:
            raise ValueError(f"Prompt exceeds safe input budget ({total_tokens} > {max_tokens})")

    raise ValueError("Prompt could not be reduced to the safe input budget")
