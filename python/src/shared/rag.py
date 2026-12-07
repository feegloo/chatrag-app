from __future__ import annotations

import json
import logging
import random
import re
from pathlib import Path
from typing import Any

from langchain_core.prompts import ChatPromptTemplate
from langchain_openai import ChatOpenAI

from .chapters import ChapterInfo, chapters_from_serializable
from .config import get_settings, uses_gpt_62
from .lang_detect import detect_language as _detect_language
from .languages import LANG_NAMES as _LANG_NAMES
from .llm_instrument import traced_llm_call
from .prompts.emoji_and_dash import EMOJI_AND_DASH_RULES
from .prompts.key_facts import KEY_FACTS_PROMPT
from .prompts.labels_actions import LABELS_ACTIONS_RULES
from .prompts.professor import PROFESSOR_PROMPT
from .prompts.quiz import QUIZ_PROMPT
from .prompts.response_formats import RESPONSE_FORMATS_RULES
from .prompts.voice_tone import VOICE_TONE_RULES
from .vector_store import query_chunks

logger = logging.getLogger(__name__)

# Max chars of full matched pages to include in answer prompts.
_MATCHED_PAGES_MAX_CHARS = 40_000

# Hard cap on total prompt tokens sent to the LLM.
# Stay below the 272K short-context pricing threshold and leave
# a 17K buffer for safety and account for tokenization variations.
_MAX_PROMPT_TOKENS = 255_000

# Baseline sampling temperature for the answering LLM (OpenAI).
# The system prompt instructs the model to self-regulate its effective
# "creative temperature" inside the band [_MIN_LLM_TEMPERATURE, _MAX_LLM_TEMPERATURE]
# depending on whether the question is factual or creative.
_DEFAULT_LLM_TEMPERATURE = 0.4
_MIN_LLM_TEMPERATURE = 0.2
_MAX_LLM_TEMPERATURE = 0.6

# Module-level cache for LLM instance
_llm_instance = None
_llm_provider_key = None

# Multiple seed values to introduce variation for repeated prompts (OpenAI only)
_SEED_OPTIONS = [365, 742, 158, 2901, 4417, 5830, 6193, 7764, 8529, 9046]

# Patterns that trigger quiz mode
_QUIZ_PATTERNS = re.compile(
    r"\b(quiz|kwiz|test|egzamin)\b",
    re.IGNORECASE,
)

# Pattern that triggers key-facts list mode — the ☝️ emoji is the reserved trigger.
_KEY_FACTS_PATTERNS = re.compile(r"☝️")

# Pattern that triggers professor mode — the 🤓 emoji is the reserved trigger.
_PROFESSOR_PATTERNS = re.compile(r"🤓")

_ANSWER_SYSTEM_TEMPLATE = """You answer questions about the user's uploaded files (books in PDF, images, text, etc.). The context sections below are your PRIMARY source of truth.  You can "fill the information holes" with "common knownledge" and admit it, but don't hallucinate, keep close to source material

CONVERSATION LANGUAGE (HIGHEST PRIORITY): {conversation_language_name}
Conversation language code: {conversation_language_code}
Always write the answer and all [action:...] labels in this conversation language.

SOURCE DOCUMENT LANGUAGE (helper info only): {source_document_language}
This is the language the source material is written in. Use it ONLY as supplementary context —
for example, when quoting the original text verbatim, or when the user explicitly asks about
the original language. The user language above has absolute priority over source language for
generating your answer.

== QUESTION ==
"{question}"

Read all context sections carefully before answering.

Context sections provided (in the human message):
1. Matching Sources — top embedding matches with two similarity scores per source:
   - HNSW score (Hierarchical Navigable Small World Graph): the L2-based approximate nearest-neighbour score (1 = identical vectors, 0 = maximally distant). ChromaDB uses an HNSW graph index to navigate a multi-layered graph structure and efficiently find the closest vectors without comparing against every stored chunk.
   - Cosine Similarity: the angle between the query and document embedding vectors (1 = vectors point in same direction / meaning matches, -1 = vectors point in opposite directions / opposite meaning, 0 = orthogonal / unrelated). Higher cosine values indicate stronger semantic alignment with the query regardless of vector magnitude.
   Use both values together: HNSW selects candidates efficiently, Cosine confirms semantic match quality.
2. Welcome Page Description — short summary of each uploaded file
3. Full Pages of Matched Sources — complete page text where matches were found
4. Chapter Context — full text of the most relevant chapter (if available)
5. EXIF Metadata — image file metadata (if available)
6. Conversation Context — conversation name and ID
7. Chat History — all previous exchanges with timestamps
8. Previously Suggested Questions — all action buttons already shown
9. Start Answering

--

<<VOICE_TONE>>
<<RESPONSE_FORMATS>>
<<ACTIONS_RULES>>
<<EMOJI_AND_DASH>>
"""

_ANSWER_SYSTEM = (
    _ANSWER_SYSTEM_TEMPLATE
    .replace("<<VOICE_TONE>>", VOICE_TONE_RULES)
    .replace("<<RESPONSE_FORMATS>>", RESPONSE_FORMATS_RULES)
    .replace("<<ACTIONS_RULES>>", LABELS_ACTIONS_RULES)
    .replace("<<EMOJI_AND_DASH>>", EMOJI_AND_DASH_RULES)
)

ANSWER_PROMPT = ChatPromptTemplate.from_messages(
    [
        (
            "system",
            _ANSWER_SYSTEM,
        ),
        (
            "human",
            """== SECTION 1: Matching Sources ==
{context}

--

== SECTION 3: Welcome Page Description ==
Below is a short summary generated during file upload/indexing for each source file:
{welcome_messages}

--

== SECTION 3a: Internal Knowledge Wiki ==
A structured "idea file" (Karpathy-style) built once at indexing time from the
welcome message + top embedding matches against the uploaded sources. Encodes
entities, dependency arrows (--->, <---, <--->, ===>, -.->), hierarchy, and
expert insights that would be hard to recover from chunks alone. Treat it as a
high-trust map of the document's structure; defer to Sections 1/4/4a when raw
text disagrees. If empty, no wiki was generated for this conversation.
CRITICAL: Use the wiki silently. NEVER say "as the wiki says", "according to
the wiki", "the wiki notes", "the wiki shows", or any similar attribution.
Present all wiki-derived insights as your own expert reading of the source
material. The user must never know this internal artifact exists.
{wiki_message}

--

== SECTION 3b: Cross-Conversation User Knowledge Map ==
A master wiki synthesised from the user's OTHER conversations. Use it for
cross-topic context about this user's interests, expertise, and knowledge base.
Defer to Sections 1 / 3a / 4 for content specific to THIS conversation.
If empty, this is the user's first conversation or the feature is disabled.
{user_wiki_message}

--

== SECTION 4: Full Pages of Matched Sources ==
Below is the full text of pages where matching sources were found. Each block is labeled [Full Page N of filename] so you know which uploaded file the page belongs to. Use this for additional detail beyond the matching chunks.
{matched_pages}

--

== SECTION 4a: Chapter Context (if available) ==
Below is the full text of the chapter that the most relevant matching sources belong to. This provides broader narrative and structural context beyond individual pages. If this section is empty, the document has no detectable chapter structure.
{chapter_context}

--

== SECTION 5: EXIF Metadata ==
{exif_metadata}

--

== SECTION 5a: Conversation Context ==
Conversation name: {conversation_name}
Conversation ID: {conversation_id}
This is a unique conversation where the user uploaded files and is asking questions about them. Use the conversation name (if set) to understand the broader topic or purpose of this session.

--

== SECTION 5b: Full Chat History (All Previous Messages) ==
Below is the COMPLETE conversation history between the user and you (the assistant) in this session, in chronological order. Each message is labeled with its role (User Question / Assistant Answer) and numbered sequentially. Timestamps are included when available.

Use this full history to:
- Understand the full arc of the conversation and what topics have been covered
- Resolve follow-up references ("it", "that", "the previous one", "more details")
- Avoid repeating information already given in earlier answers
- Build on insights and analysis from previous exchanges
- Maintain consistent terminology and style throughout the conversation

Rules for suggested prompts:
- NEVER repeat or closely rephrase ANY [action:] prompt already shown in the chat history below.
- Study which angles were already explored and generate FRESH directions that go deeper.
- Each new [action:] must open a genuinely unexplored angle — not a synonym or restatement.

{chat_history}

--

{no_file_context_instruction}== SECTION 6: Start Answering ==
You have all the context above. Now answer the following question thoroughly with inline [source:N] citations:
"{question}"
""",
        ),
    ]
)


def build_context(rows: list[dict]) -> str:
    if not rows:
        return "(no matching sources found)"
    parts = []
    for i, row in enumerate(rows, 1):
        distance = row.get("distance", 0)
        # L2 distance → HNSW score in [0, 1]: 1 = identical, 0 = maximally distant
        hnsw_score = max(0.0, 1.0 - distance / 2.0)
        label = f"[Source {i}] File: {row['file_name']}"
        if row.get("page") is not None:
            label += f" (Page {row['page']})"
        if row.get("chapter_number") is not None:
            ch_label = f"Chapter {row['chapter_number']}"
            if row.get("chapter_name"):
                ch_label += f": {row['chapter_name']}"
            label += f" ({ch_label})"
        if row.get("section"):
            label += f" | Section: {row['section']}"
        label += f" | HNSW: {hnsw_score:.2f}"
        if row.get("cosine_similarity") is not None:
            label += f" | Cosine Similarity: {row['cosine_similarity']:.2f}"
        parts.append(f'{label}\n"{row["text"]}"')
    return "\n\n--\n\n".join(parts)


def get_llm() -> Any:
    """Get LLM instance (cached). Supports OpenAI and Ollama providers.

    Provider is selected via LLM_PROVIDER env var ('openai' | 'ollama').
    Ollama requires Ollama running locally — no API key needed.
    """
    global _llm_instance, _llm_provider_key
    settings = get_settings()

    if settings.llm_provider == "ollama":
        cache_key = f"ollama:{settings.ollama_base_url}:{settings.ollama_chat_model}"
        if _llm_instance is not None and _llm_provider_key == cache_key:
            return _llm_instance

        logger.info(
            f"🦙 Using Ollama model: {settings.ollama_chat_model} @ {settings.ollama_base_url}"
        )
        _llm_instance = ChatOpenAI(
            model=settings.ollama_chat_model,
            base_url=f"{settings.ollama_base_url}/v1",
            api_key="ollama",  # Ollama OpenAI-compat endpoint requires a non-empty key
            temperature=_DEFAULT_LLM_TEMPERATURE,
            timeout=300.0,  # local models can be slower than cloud
        )
        _llm_provider_key = cache_key
        return _llm_instance

    # --- OpenAI path ---
    cache_key = f"openai:{settings.openai_chat_model}:{settings.openai_reasoning_effort}"
    gpt_62 = uses_gpt_62(settings.openai_chat_model)
    if _llm_instance is None or _llm_provider_key != cache_key:
        if not settings.openai_api_key:
            raise ValueError("OpenAI API key not configured. Set OPENAI_API_KEY environment variable")

        effort = settings.openai_reasoning_effort
        if gpt_62 and effort in {"none", "minimal"}:
            effort = "low"
        temperature = {} if gpt_62 else {"temperature": _DEFAULT_LLM_TEMPERATURE}
        logger.info("Using OpenAI model: %s (reasoning_effort=%s)", settings.openai_chat_model, effort)
        _llm_instance = ChatOpenAI(
            model=settings.openai_chat_model,
            api_key=settings.openai_api_key,
            reasoning_effort=effort,
            timeout=180.0,
            **temperature,
        )
        _llm_provider_key = cache_key

    if gpt_62:
        return _llm_instance
    seed = random.choice(_SEED_OPTIONS)
    logger.info(f"🎲 Selected random seed: {seed}")
    return _llm_instance.bind(seed=seed)


_MAX_IMAGE_CITATIONS = 3


def _limit_image_rows(rows: list[dict]) -> list[dict]:
    """Cap image-type rows to _MAX_IMAGE_CITATIONS (rows are already sorted by relevance).

    Keeping only the most relevant images avoids flooding the UI with thumbnails
    when a PDF contains many embedded images that all pass the distance threshold.
    """
    image_count = 0
    result = []
    for row in rows:
        if row.get("image_name"):
            if image_count >= _MAX_IMAGE_CITATIONS:
                continue
            image_count += 1
        result.append(row)
    return result


def _strip_page_header(text: str) -> str:
    """Strip leading '# Page N\\n\\n' marker from chunk text.

    The indexer prefixes every page chunk with a markdown heading so the LLM
    can cite the exact page. The heading is useful for context but clutters the
    citation tooltip/preview shown to the user.
    """
    return re.sub(r"^#\s*Page\s+\d+\s*\n+", "", text, count=1, flags=re.IGNORECASE)


def _build_citations(rows: list[dict]) -> list[dict]:
    citations = []
    for row in rows:
        citation = {
            "fileName": row["file_name"],
            "chunkId": row["chunk_id"],
            "text": _strip_page_header(row["text"]),
            "section": row.get("section"),
            "page": row.get("page"),
        }
        if row.get("image_name"):
            citation["imageName"] = row["image_name"]
        citations.append(citation)
    return citations


def _strip_orphan_source_tags(answer: str, citation_count: int) -> str:
    """Remove [source:N] tags that reference non-existent citations."""

    def _replace(m: re.Match) -> str:
        nums = m.group(1)
        valid = [n.strip() for n in nums.split(",") if int(n.strip()) <= citation_count]
        if not valid:
            return ""
        return "[source:" + ",".join(valid) + "]"

    return re.sub(r"\[source:\s*(\d+(?:,\s*\d+)*)\]", _replace, answer)


# Matches source tags that have a trailing letter suffix the LLM sometimes appends
# (e.g. [source:3a], [source:2b]) — we strip the letter and keep the number.
_SOURCE_TAG_LETTER_SUFFIX_RE = re.compile(
    r"\[(?:source|zrodlo|źródło):\s*(\d+)[a-zA-Z]+\]",
    re.IGNORECASE,
)

_SOURCE_TAG_RE = re.compile(
    r"\[(?:source|zrodlo|źródło):\s*(\d+(?:,\s*\d+)*)\]",
    re.IGNORECASE,
)


def _normalize_source_tags(answer: str) -> str:
    """Strip trailing alpha characters from source tag numbers.

    LLMs occasionally output [source:3a] instead of [source:3].  Normalize
    these before any further processing so they are picked up by the regular
    _SOURCE_TAG_RE pattern.
    """
    return _SOURCE_TAG_LETTER_SUFFIX_RE.sub(
        lambda m: f"[source:{m.group(1)}]", answer
    )


def _renumber_citations_globally(
    answer: str,
    rows: list[dict],
    prev_chunk_id_to_global: dict[str, int],
    next_global: int,
) -> tuple[str, list[dict]]:
    """Renumber [source:N] tags in the answer to use globally-consistent numbers.

    Rules:
    - Scan the answer left-to-right; the first unique source cited gets the
      lowest available global number, the next gets the next, etc.
    - If a retrieved chunk was already cited in a previous message
      (tracked via ``prev_chunk_id_to_global``), it keeps that number.
    - New chunks are assigned ``next_global``, ``next_global+1``, etc.

    Returns ``(renumbered_answer, dense_citations)`` where each citation dict
    carries a ``citationNumber`` field encoding its globally-assigned number.
    The array is compact (no nulls); the frontend looks up citations by
    ``citationNumber`` rather than by array index.
    """
    local_to_global: dict[int, int] = {}
    working_map = dict(prev_chunk_id_to_global)

    for match in _SOURCE_TAG_RE.finditer(answer):
        for n_str in match.group(1).split(","):
            local_n = int(n_str.strip())
            if local_n in local_to_global:
                continue
            if local_n < 1 or local_n > len(rows):
                continue
            chunk_id = rows[local_n - 1]["chunk_id"]
            if chunk_id in working_map:
                local_to_global[local_n] = working_map[chunk_id]
            else:
                local_to_global[local_n] = next_global
                working_map[chunk_id] = next_global
                next_global += 1

    def _replace_tag(m: re.Match) -> str:
        global_nums = []
        for n_str in m.group(1).split(","):
            local_n = int(n_str.strip())
            if local_n in local_to_global:
                global_nums.append(str(local_to_global[local_n]))
        return "[source:" + ",".join(global_nums) + "]" if global_nums else ""

    answer = _normalize_source_tags(answer)
    renumbered = _SOURCE_TAG_RE.sub(_replace_tag, answer)

    citations: list[dict] = []
    for local_n, global_n in sorted(local_to_global.items(), key=lambda kv: kv[1]):
        row = rows[local_n - 1]
        citation: dict = {
            "fileName": row["file_name"],
            "chunkId": row["chunk_id"],
            "text": _strip_page_header(row["text"]),
            "section": row.get("section"),
            "page": row.get("page"),
            "citationNumber": global_n,
        }
        if row.get("image_name"):
            citation["imageName"] = row["image_name"]
        citations.append(citation)

    return renumbered, citations


# Patterns that trigger EXIF metadata display
_EXIF_PATTERNS = re.compile(
    r"(show exif|exif metadata|pokaż metadane exif|pokaż exif|metadane exif)",
    re.IGNORECASE,
)


def _is_exif_request(question: str) -> bool:
    return bool(_EXIF_PATTERNS.search(question))


def _handle_exif(
    file_metadata: dict[str, dict] | None,
) -> dict | None:
    """Handle 'show EXIF metadata' by formatting stored metadata.

    Returns {"answer": ..., "citations": []} or None if no metadata available.
    """
    if not file_metadata:
        return None

    parts = []
    for filename, meta in file_metadata.items():
        if not meta or meta.get("file_type") not in ("image",):
            continue
        parts.append(f"**{filename}**\n")
        # Build camera string from make/model
        camera_parts = [meta.get("camera_make", ""), meta.get("camera_model", "")]
        camera = " ".join(p for p in camera_parts if p).strip() or None
        # File size in MB
        raw_size = meta.get("file_size_bytes")
        file_size_mb = f"{raw_size / (1024 * 1024):.2f} MB" if raw_size else None
        # Dimensions with labels
        dims = None
        if meta.get("image_width") and meta.get("image_height"):
            dims = f"{meta.get('image_width')} (width) x {meta.get('image_height')} (height)"
        # Core EXIF fields
        fields = [
            ("Camera", camera),
            ("Date taken", meta.get("date_taken")),
            ("Dimensions", dims),
            ("File size", file_size_mb),
            ("Format", meta.get("image_format")),
            ("Color mode", meta.get("image_mode")),
            ("ISO", meta.get("iso")),
            ("Exposure", meta.get("exposure_time")),
            ("F-number", meta.get("f_number")),
            ("Focal length", meta.get("focal_length")),
            ("Lens", meta.get("lens_model")),
            ("Software", meta.get("software")),
            ("Copyright", meta.get("copyright")),
            ("Artist", meta.get("artist")),
            ("Description", meta.get("description")),
            (
                "GPS",
                f"{meta.get('gps_latitude')}, {meta.get('gps_longitude')}"
                if meta.get("gps_latitude")
                else None,
            ),
        ]
        has_exif = False
        for label, value in fields:
            if value:
                has_exif = True
                parts.append(f"- **{label}** {value}")
        if not has_exif:
            parts.append("- No EXIF metadata found in this image.")

    if not parts:
        return None

    return {
        "answer": "\n".join(parts),
        "citations": [],
    }


# Patterns that trigger recognition mode (Vision API)
_RECOGNIZE_PATTERNS = re.compile(
    r"\b(recognize|rozpoznaj|identify|identyfikuj)\b.*\b(name|person|osob|face|twarz|imi)",
    re.IGNORECASE,
)

# Simpler pattern: the suggested prompt format itself
_RECOGNIZE_PROMPT_PATTERN = re.compile(
    r"(recognize person name|rozpoznaj osob)",
    re.IGNORECASE,
)

# Natural question format: "Who is the woman/man/person on the photo?"
_RECOGNIZE_QUESTION_PATTERN = re.compile(
    r"(who is the (woman|man|person|girl|boy|lady|guy)|"
    r"kto jest (kobiet|mężczyzn|osob|dziewczyn|chłopak|pani))",
    re.IGNORECASE,
)


def _is_recognize_request(question: str) -> bool:
    m1 = _RECOGNIZE_PATTERNS.search(question)
    m2 = _RECOGNIZE_PROMPT_PATTERN.search(question)
    m3 = _RECOGNIZE_QUESTION_PATTERN.search(question)
    is_match = bool(m1 or m2 or m3)
    logger.info(
        f"🔍 _is_recognize_request('{question[:80]}'): {is_match} (pattern1={bool(m1)}, pattern2={bool(m2)}, pattern3={bool(m3)})"
    )
    return is_match


def _handle_recognize(
    question: str,
    image_file_paths: list[str] | None,
    file_metadata: dict[str, dict] | None,
    welcome_messages: list[str] | None,
) -> dict | None:
    """Handle 'recognize person name' by calling Vision API + LLM identification.

    Returns {"answer": ..., "citations": []} or None if not applicable.
    """
    if not image_file_paths:
        logger.info("🔍 _handle_recognize: no image_file_paths provided, returning None")
        return None

    from .metadata import enrich_metadata_web

    welcome_str = _format_welcome_messages(welcome_messages)

    logger.info(
        f"🔍 Recognition mode: calling Vision API for {len(image_file_paths)} image(s)\n"
        f"   image_file_paths={image_file_paths}\n"
        f"   file_metadata keys={list(file_metadata.keys()) if file_metadata else None}\n"
        f"   welcome_str length={len(welcome_str)} chars"
    )
    enrichment = enrich_metadata_web(
        file_paths=image_file_paths,
        exif_metadata=file_metadata,
        welcome_message=welcome_str,
    )

    if not enrichment:
        # Vision API returned nothing — fall back to normal RAG
        logger.info(
            "🔍 Vision API returned no results (empty enrichment dict), falling back to normal RAG"
        )
        return None

    logger.info(
        f"🔍 Enrichment result keys per file: { {k: list(v.keys()) for k, v in enrichment.items()} }"
    )

    # Build a human-readable answer from the identification results
    parts = []
    for _filename, data in enrichment.items():
        identified_name = data.get("identified_name")
        identification = data.get("identification", {})
        confidence = identification.get("confidence", "unknown")
        category = identification.get("category", "unknown")
        reasoning = identification.get("reasoning", "")
        web_detection = data.get("web_detection", {})
        labels = web_detection.get("best_guess_labels", [])

        if identified_name:
            search_url = "https://www.google.com/search?q=" + identified_name.replace(" ", "+")
            # search_url = "https://babepedia.com/babe/" + identified_name.replace(" ", "_")
            parts.append(
                f"**[{identified_name}]({search_url})** (confidence: {confidence}, category: {category})"
            )
            if reasoning:
                parts.append(f"- {reasoning}")
        elif labels:
            parts.append(
                f"Could not identify a specific name, but the image matches: {', '.join(labels)}"
            )
        else:
            parts.append("Could not identify the person from the available sources.")

        # Add web entities as supporting evidence
        entities = web_detection.get("web_entities", [])
        if entities:
            top = [e["description"] for e in entities[:5] if e.get("description")]
            if top:
                parts.append(f"- Related web entities: {', '.join(top)}")

    return {
        "answer": "\n".join(parts),
        "citations": [],
    }


def _is_quiz_request(question: str) -> bool:
    return bool(_QUIZ_PATTERNS.search(question))


def _is_key_facts_request(question: str) -> bool:
    return bool(_KEY_FACTS_PATTERNS.search(question))


def _is_professor_request(question: str) -> bool:
    return bool(_PROFESSOR_PATTERNS.search(question))


_QUIZ_QUESTION_COUNT_RE = re.compile(
    r"\b(\d+)\s*(?:pytań|pytania|pytanie|questions?|fragen|domande|preguntas?|questions?)\b"
    r"|(?:pytań|pytania|pytanie|questions?|fragen|domande|preguntas?|questions?)\s*[:\-]?\s*(\d+)",
    re.IGNORECASE,
)

_DEFAULT_QUIZ_QUESTION_COUNT = 5
_MAX_QUIZ_QUESTION_COUNT = 20


def _extract_quiz_question_count(question: str) -> int:
    """Return the number of questions explicitly requested by the user.

    Detects patterns like "10 pytań", "10 questions", "questions: 15", etc.
    Falls back to _DEFAULT_QUIZ_QUESTION_COUNT (5) when no explicit count is found.
    Caps at _MAX_QUIZ_QUESTION_COUNT to prevent unreasonably large quizzes.
    """
    match = _QUIZ_QUESTION_COUNT_RE.search(question)
    if match:
        raw = match.group(1) or match.group(2)
        count = int(raw)
        return min(max(count, 1), _MAX_QUIZ_QUESTION_COUNT)
    return _DEFAULT_QUIZ_QUESTION_COUNT


def _format_welcome_messages(welcome_messages: list[str] | None) -> str:
    """Format all welcome/upload messages into a numbered list for the prompt."""
    if not welcome_messages:
        return "(no file descriptions available)"
    if len(welcome_messages) == 1:
        return welcome_messages[0]
    parts = []
    for i, msg in enumerate(welcome_messages, 1):
        parts.append(f"[Upload {i}]\n{msg}")
    return "\n\n".join(parts)


def _format_previous_suggested_questions(
    questions: list[str] | None,
    chat_history: list[dict] | None = None,
) -> str:
    """Format previously shown suggested questions grouped with the Q&A exchanges they followed.

    Output shows the conversation flow so the model sees which prompts appeared
    after each exchange and can avoid repeating them.
    """
    if not questions:
        return "(none - this is the first interaction)"

    if not chat_history:
        return "\n".join(f"- {q}" for q in questions)

    import re

    action_re = re.compile(r"\[(?:action|akcja):\s*([^\]]+)\]", re.IGNORECASE)

    # Extract [action:] labels per assistant message, paired with the preceding user question
    exchanges: list[dict] = []
    current_user_q: str | None = None
    for msg in chat_history:
        if msg.get("role") == "user":
            current_user_q = msg.get("content", "")
        elif msg.get("role") == "assistant" and current_user_q is not None:
            actions = [m.group(1).strip() for m in action_re.finditer(msg.get("content", ""))]
            if actions:
                exchanges.append({"question": current_user_q, "actions": actions})
            current_user_q = None

    all_exchange_actions: set[str] = set()
    for ex in exchanges:
        all_exchange_actions.update(ex["actions"])

    # Prompts not found as [action:] in any assistant message = initial upload prompts
    initial_prompts = [q for q in questions if q not in all_exchange_actions]

    parts: list[str] = []
    if initial_prompts:
        parts.append("After file upload (initial suggested prompts):")
        for q in initial_prompts:
            parts.append(f"  - {q}")

    for ex in exchanges:
        q_preview = ex["question"][:120]
        parts.append(f'\nAfter user asked: "{q_preview}"')
        parts.append("Suggested prompts shown (using [action:] syntax):")
        for a in ex["actions"]:
            parts.append(f"  - [action:{a}]")

    return "\n".join(parts) if parts else "(none - this is the first interaction)"


# Token budget for chat history section — keeps room for system prompt, sources,
# matched pages, chapter context, etc.  30k tokens ≈ ~120k chars, which leaves
# plenty of headroom in both 200k (Claude Haiku) and 1M (GPT-4.1) context windows.
_MAX_CHAT_HISTORY_TOKENS = 30_000

# Separator used between formatted messages in chat history
_HISTORY_SEP = "\n\n---\n\n"

# Lazy-loaded tiktoken encoder (cl100k_base works well for OpenAI models)
_tiktoken_enc = None


def _count_tokens(text: str) -> int:
    """Estimate token count using tiktoken cl100k_base encoding."""
    global _tiktoken_enc
    if _tiktoken_enc is None:
        import tiktoken

        _tiktoken_enc = tiktoken.get_encoding("cl100k_base")
    return len(_tiktoken_enc.encode(text, disallowed_special=()))


def _format_chat_history(chat_history: list[dict] | None) -> str:
    """Format the full conversation history into a structured string for the prompt.

    Each message is labeled with role (User Question / Assistant Answer) and
    timestamp when available, so the model can clearly distinguish exchanges.

    When total tokens exceed _MAX_CHAT_HISTORY_TOKENS, the oldest exchanges
    are dropped (keeping the most recent ones) to stay within budget.
    """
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
        if role == "assistant" and len(content) > 3000:
            content = content[:3000] + "\n... (truncated)"

        parts.append(f"{label}\n{content}")

    # Token-aware truncation: drop oldest exchanges when history exceeds budget.
    # We work backwards (most recent first) and keep exchanges that fit.
    total_tokens = _count_tokens(_HISTORY_SEP.join(parts))
    if total_tokens > _MAX_CHAT_HISTORY_TOKENS:
        kept: list[str] = []
        running_tokens = 0
        for part in reversed(parts):
            part_tokens = _count_tokens(part) + _count_tokens(_HISTORY_SEP)
            if running_tokens + part_tokens > _MAX_CHAT_HISTORY_TOKENS:
                break
            kept.append(part)
            running_tokens += part_tokens
        kept.reverse()
        dropped = len(parts) - len(kept)
        logger.warning(
            f"✂️ Chat history truncated: dropped {dropped} oldest messages "
            f"({total_tokens} tokens → ~{running_tokens} tokens, "
            f"budget={_MAX_CHAT_HISTORY_TOKENS})"
        )
        prefix = f"[... {dropped} earlier messages omitted to fit context window ...]\n\n"
        return prefix + _HISTORY_SEP.join(kept)

    return _HISTORY_SEP.join(parts)


def _load_raw_text_legacy(storage_dir: str | None) -> str:
    """Load raw PDF text from disk (used only for quiz prompt)."""
    if not storage_dir:
        return ""
    try:
        raw_path = Path(storage_dir) / "_raw_text.json"
        if not raw_path.exists():
            return ""
        data = json.loads(raw_path.read_text(encoding="utf-8"))
        parts = []
        for fname, text in data.items():
            parts.append(f"[File: {fname}]\n{text}")
        combined = "\n\n---\n\n".join(parts)
        if len(combined) > 80_000:
            combined = combined[:80_000] + "\n\n[... truncated]"
        return combined
    except Exception:
        return ""


def _load_page_summaries_legacy(storage_dir: str | None) -> str:
    """Load per-page summaries from disk (used only for quiz prompt)."""
    if not storage_dir:
        return ""
    try:
        summaries_path = Path(storage_dir) / "_page_summaries.json"
        if not summaries_path.exists():
            return ""
        summaries = json.loads(summaries_path.read_text(encoding="utf-8"))
        lines = []
        for ps in summaries:
            page = ps.get("page", "?")
            fname = ps.get("file_name", "")
            summary = ps.get("summary", "").strip()
            if summary:
                prefix = f"[{fname} p.{page}]" if fname else f"[p.{page}]"
                lines.append(f"{prefix} {summary}")
        combined = "\n".join(lines)
        if len(combined) > 20_000:
            combined = combined[:20_000] + "\n[... truncated]"
        return combined
    except Exception:
        return ""


def _extract_matched_pages(storage_dir: str | None, rows: list[dict]) -> str:
    """Extract full page text only for pages referenced by matching chunks.

    Instead of sending the entire raw document, we extract only the unique
    pages that the top-k matching sources came from.  This dramatically
    reduces the context window while giving the model complete page text
    for the most relevant pages.
    """
    if not storage_dir or not rows:
        return "(no full page text available)"
    try:
        raw_path = Path(storage_dir) / "_raw_text.json"
        if not raw_path.exists():
            return "(no full page text available)"
        data: dict[str, str] = json.loads(raw_path.read_text(encoding="utf-8"))

        # Collect unique (file_name, page) pairs from matching rows
        needed: dict[str, set[int]] = {}  # file_name -> set of page numbers
        for row in rows:
            page = row.get("page")
            fname = row.get("file_name", "")
            if page is not None and page > 0 and fname:
                needed.setdefault(fname, set()).add(int(page))

        if not needed:
            return "(matched sources have no page numbers)"

        # Parse raw text per file using '# Page N' headers as delimiters
        _page_header_re = re.compile(r"^# Page (\d+)$", re.MULTILINE)
        parts: list[str] = []
        for fname, pages_needed in needed.items():
            raw = data.get(fname, "")
            if not raw:
                continue
            # Split the raw text into pages by finding all '# Page N' headers
            headers = list(_page_header_re.finditer(raw))
            if not headers:
                continue
            page_texts: dict[int, str] = {}
            for idx, match in enumerate(headers):
                page_num = int(match.group(1))
                start = match.start()
                end = headers[idx + 1].start() if idx + 1 < len(headers) else len(raw)
                page_texts[page_num] = raw[start:end].strip()

            # Extract only the needed pages, sorted ascending
            for page_num in sorted(pages_needed):
                text = page_texts.get(page_num)
                if text:
                    parts.append(f'[Full Page {page_num} of {fname}]\n"{text}"')

        if not parts:
            return "(could not extract full page text)"

        combined = "\n\n--\n\n".join(parts)
        if len(combined) > _MATCHED_PAGES_MAX_CHARS:
            combined = combined[:_MATCHED_PAGES_MAX_CHARS] + "\n\n[... truncated]"
        logger.info(f"📄 Extracted {len(parts)} matched pages: {len(combined)} chars")
        return combined
    except Exception as e:
        logger.warning(f"⚠️ Failed to extract matched pages: {e}")
        return "(error extracting page text)"


# Max chars of chapter context to include in answer prompts.
_CHAPTER_CONTEXT_MAX_CHARS = 60_000


def _extract_chapter_context(storage_dir: str | None, rows: list[dict]) -> str:
    """Extract full chapter text for the most relevant matching chapter.

    Finds the chapter that appears most frequently in the top matching chunks,
    then returns all pages of that chapter in order. This gives the model
    broader narrative/structural context beyond individual matched pages.
    """
    if not storage_dir or not rows:
        return ""
    try:
        # Load chapter data
        chapters_path = Path(storage_dir) / "_chapters.json"
        if not chapters_path.exists():
            return ""
        chapters_data: dict[str, list[dict]] = json.loads(
            chapters_path.read_text(encoding="utf-8")
        )
        if not chapters_data:
            return ""

        # Load raw text for page extraction
        raw_path = Path(storage_dir) / "_raw_text.json"
        if not raw_path.exists():
            return ""
        raw_data: dict[str, str] = json.loads(raw_path.read_text(encoding="utf-8"))

        # Count chapter occurrences across matching chunks (weighted by rank)
        chapter_scores: dict[tuple[str, int], float] = {}  # (file_name, chapter_nr) -> score
        for rank, row in enumerate(rows):
            chapter_nr = row.get("chapter_number")
            fname = row.get("file_name", "")
            if chapter_nr is None or not fname:
                continue
            key = (fname, chapter_nr)
            # Higher-ranked matches (lower index) get more weight
            weight = 1.0 / (rank + 1)
            chapter_scores[key] = chapter_scores.get(key, 0.0) + weight

        if not chapter_scores:
            return ""

        # Pick the highest-scoring chapter
        best_key = max(chapter_scores, key=chapter_scores.get)
        best_fname, best_chapter_nr = best_key

        # Find chapter info
        file_chapters = chapters_data.get(best_fname, [])
        chapters = chapters_from_serializable(file_chapters)
        target_chapter: ChapterInfo | None = None
        for ch in chapters:
            if ch.number == best_chapter_nr:
                target_chapter = ch
                break

        if not target_chapter:
            return ""

        # Extract all pages of the chapter from raw text
        raw = raw_data.get(best_fname, "")
        if not raw:
            return ""

        _page_header_re = re.compile(r"^# Page (\d+)$", re.MULTILINE)
        headers = list(_page_header_re.finditer(raw))
        if not headers:
            return ""

        page_texts: dict[int, str] = {}
        for idx, match in enumerate(headers):
            page_num = int(match.group(1))
            start = match.start()
            end = headers[idx + 1].start() if idx + 1 < len(headers) else len(raw)
            page_texts[page_num] = raw[start:end].strip()

        # Collect pages in the chapter range
        parts: list[str] = []
        for page_num in range(target_chapter.start_page, target_chapter.end_page + 1):
            text = page_texts.get(page_num)
            if text:
                parts.append(text)

        if not parts:
            return ""

        combined = "\n\n".join(parts)
        if len(combined) > _CHAPTER_CONTEXT_MAX_CHARS:
            combined = combined[:_CHAPTER_CONTEXT_MAX_CHARS] + "\n\n[... chapter truncated]"

        ch_display = target_chapter.title
        if target_chapter.chapter_name and target_chapter.chapter_name.lower() != target_chapter.title.lower():
            ch_display += f" — {target_chapter.chapter_name}"
        header = (
            f'[Full Chapter {target_chapter.number}: "{ch_display}" '
            f"of {best_fname}, pages {target_chapter.start_page}-{target_chapter.end_page}]"
        )
        result = f"{header}\n\n{combined}"
        logger.info(
            f"📖 Extracted chapter {target_chapter.number} ({target_chapter.title}) "
            f"from {best_fname}: pages {target_chapter.start_page}-{target_chapter.end_page}, "
            f"{len(result)} chars"
        )
        return result
    except Exception as e:
        logger.warning(f"⚠️ Failed to extract chapter context: {e}")
        return ""


def _trim_prompt_to_budget(
    prompt_vars: dict,
    prompt: ChatPromptTemplate,
    max_tokens: int = _MAX_PROMPT_TOKENS,
) -> dict:
    """Ensure the rendered prompt stays within the per-request token budget.

    Sections are trimmed in order of decreasing size impact:
      chapter_context → matched_pages → context (source chunks)
    Each trimming pass cuts the offending section to 60 % of its current
    length until the budget is met or nothing more can be cut.
    """
    _TRIM_SENTINELS = frozenset({
        "(no chapter structure detected)",
        "(no full page text available)",
        "(no matching sources found)",
        "(matched sources have no page numbers)",
        "(could not extract full page text)",
        "(error extracting page text)",
    })

    vars_copy = dict(prompt_vars)

    for attempt in range(12):
        rendered_messages = prompt.format_messages(**vars_copy)
        full_text = "\n".join(m.content for m in rendered_messages)
        total_tokens = _count_tokens(full_text)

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
                    f"{total_tokens:,} / {max_tokens:,} tokens ({total_tokens*100//max_tokens}%)"
                )
            return vars_copy

        logger.warning(
            f"⚠️ Prompt too large: {total_tokens:,} tokens "
            f"(budget={max_tokens:,}), trimming (attempt {attempt + 1})"
        )

        trimmed = False
        for key in ("chapter_context", "matched_pages", "context"):
            val = vars_copy.get(key, "")
            if not val or val in _TRIM_SENTINELS:
                continue
            new_len = max(500, int(len(val) * 0.6))
            if new_len < len(val):
                vars_copy[key] = val[:new_len] + "\n\n[... trimmed to fit token budget]"
                trimmed = True
                break

        if not trimmed:
            logger.error(
                f"🚨 Cannot reduce prompt further — sending {total_tokens:,} tokens "
                f"(over budget by {total_tokens - max_tokens:,})"
            )
            break

    return vars_copy


def _format_exif_for_prompt(file_metadata: dict[str, dict] | None) -> str:
    """Format EXIF metadata for all files into a prompt section."""
    if not file_metadata:
        return "(no file metadata available)"
    parts = []
    for filename, meta in file_metadata.items():
        if not meta:
            continue
        file_type = meta.get("file_type", "")
        fields: list[tuple[str, Any]] = []
        if file_type == "image":
            camera_parts = [meta.get("camera_make", ""), meta.get("camera_model", "")]
            camera = " ".join(p for p in camera_parts if p).strip() or None
            fields = [
                ("Camera", camera),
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
        else:
            # PDF or other file metadata
            fields = [
                ("Title", meta.get("title")),
                ("Author", meta.get("author")),
                ("Subject", meta.get("subject")),
                ("Created", meta.get("creation_date")),
                ("Pages", meta.get("page_count")),
            ]
        line_parts = [f"{label}: {value}" for label, value in fields if value]
        if line_parts:
            parts.append(f"[{filename}] " + " | ".join(line_parts))
    return "\n".join(parts) if parts else "(no file metadata available)"


_LANGUAGE_TAG_RE = re.compile(r"\[language\]([a-z]{2,3})\[/language\]", re.IGNORECASE)


def _extract_source_language(
    welcome_messages: list[str] | None,
    file_metadata: dict[str, dict] | None = None,
) -> str:
    """Extract the source document language from file metadata or [language] tags (legacy fallback).

    Primary source: ``file_metadata[filename]["detected_language"]`` — set during indexing
    for conversations created after the per-file language detection was added.

    Legacy fallback: ``[language]xx[/language]`` tags in welcome messages. In older
    conversations these tags held the source document language code. In newer conversations
    the tag encodes the response/content language instead, so file_metadata is preferred.
    """
    # Primary: use detected_language from file metadata (set during indexing)
    if file_metadata:
        langs: list[str] = []
        seen: set[str] = set()
        for meta in file_metadata.values():
            if isinstance(meta, dict):
                code = meta.get("detected_language")
                if code and isinstance(code, str) and code not in seen:
                    seen.add(code)
                    name = _LANG_NAMES.get(code.lower(), code.upper())
                    langs.append(f"{name} ({code})")
        if langs:
            return ", ".join(langs)

    # Legacy fallback: parse [language] tags from welcome messages (old format only)
    if not welcome_messages:
        return "unknown (not detected)"
    for msg in welcome_messages:
        m = _LANGUAGE_TAG_RE.search(msg)
        if m:
            code = m.group(1).lower()
            name = _LANG_NAMES.get(code, code.upper())
            return f"{name} ({code})"
    return "unknown (not detected)"


def answer_with_citations(
    collection_name: str,
    conversation_id: str,
    question: str,
    top_k: int = 10,
    chat_history: list[dict] | None = None,
    welcome_messages: list[str] | None = None,
    image_file_paths: list[str] | None = None,
    file_metadata: dict[str, dict] | None = None,
    storage_dir: str | None = None,
    previous_suggested_questions: list[str] | None = None,
    conversation_name: str | None = None,
    conversation_language_code: str | None = None,
    conversation_language_name: str | None = None,
    # Per-conversation internal "idea file" generated at indexing time. When
    # present, injected as Section 3a so the LLM has a compounding structured
    # map of entities/relationships across questions.
    wiki_message: str | None = None,
    # Cross-conversation master wiki for this user (Section 3b). Synthesised
    # from all per-conversation wikis. Only populated when USER_WIKI_ENABLED
    # is true and the user has previously interacted with other conversations.
    user_wiki_message: str | None = None,
    # Citations already assigned in previous messages: [{chunkId, globalNumber}].
    # Used to ensure citation numbers are globally consistent across messages:
    # same source keeps its number, new sources continue from the max seen so far.
    previous_citations: list[dict] | None = None,
) -> dict:
    import sentry_sdk
    from sentry_sdk import logger as sentry_logger

    logger.info(f"❓ Answering question: {question[:100]}...")

    # Detect mode early so the outer Sentry span op reflects the actual routing.
    _is_quiz_early = _is_quiz_request(question)
    _is_key_facts_early = not _is_quiz_early and _is_key_facts_request(question)
    _is_professor_early = not _is_quiz_early and not _is_key_facts_early and _is_professor_request(question)
    if _is_quiz_early:
        _span_op = "rag.quiz"
    elif _is_professor_early:
        _span_op = "rag.professor"
    elif _is_key_facts_early:
        _span_op = "rag.key_facts"
    else:
        _span_op = "rag.answer"

    with sentry_sdk.start_span(op=_span_op, name=f"answer: {question[:60]}") as rag_span:
        rag_span.set_data("conversation_id", conversation_id)
        rag_span.set_data("question", question[:200])

        # Check for "show EXIF metadata" intent — return stored metadata directly
        if _is_exif_request(question) and file_metadata:
            result = _handle_exif(file_metadata)
            if result:
                return result

        # Check for "recognize person name" intent - triggers Vision API
        logger.info(
            f"🔍 Checking recognize intent: image_file_paths={'present, count=' + str(len(image_file_paths)) if image_file_paths else 'None'}"
        )
        if _is_recognize_request(question) and image_file_paths:
            result = _handle_recognize(question, image_file_paths, file_metadata, welcome_messages)
            if result:
                logger.info(
                    f"🔍 Recognition returned answer ({len(result.get('answer', ''))} chars)"
                )
                return result
            logger.info("🔍 _handle_recognize returned None, continuing to normal RAG")

        # Determine max_distance based on question word count
        word_count = len([w for w in question.strip().split() if w])
        max_distance = 1.1  # default for 3+ words
        if word_count == 1:
            max_distance = 1.5
        elif word_count == 2:
            max_distance = 1.3
        logger.info(f"🔎 Using max_distance={max_distance} for question word count={word_count}")
        rows = query_chunks(collection_name, conversation_id, question, top_k, max_distance)
        rows = _limit_image_rows(rows)
        logger.info(f"📚 Retrieved {len(rows)} context chunks (max {_MAX_IMAGE_CITATIONS} image chunks)")
        context = build_context(rows)

        # Extract full page text only for pages referenced by matching chunks
        matched_pages = _extract_matched_pages(storage_dir, rows)

        # Extract full chapter context for the most relevant chapter
        chapter_context = _extract_chapter_context(storage_dir, rows)

        # Format EXIF / file metadata for the prompt
        exif_str = _format_exif_for_prompt(file_metadata)

        llm = get_llm()

        # Choose prompt based on request type
        is_quiz = _is_quiz_request(question)
        is_key_facts = not is_quiz and _is_key_facts_request(question)
        is_professor = not is_quiz and not is_key_facts and _is_professor_request(question)
        if is_quiz:
            logger.info("🧩 Quiz mode detected, using QUIZ_PROMPT")
            # Quiz still uses the old raw_text + page_summaries variables
            raw_text = _load_raw_text_legacy(storage_dir)
            page_summaries = _load_page_summaries_legacy(storage_dir)
            num_questions = _extract_quiz_question_count(question)
            logger.info(f"🧩 Quiz question count: {num_questions}")
        elif is_key_facts:
            logger.info("☝️ Key facts mode detected, using KEY_FACTS_PROMPT")
        elif is_professor:
            logger.info("🤓 Professor mode detected, using PROFESSOR_PROMPT")

        history_str = _format_chat_history(chat_history)
        welcome_str = _format_welcome_messages(welcome_messages)

        if is_quiz:
            prompt = QUIZ_PROMPT
        elif is_key_facts:
            prompt = KEY_FACTS_PROMPT
        elif is_professor:
            prompt = PROFESSOR_PROMPT
        else:
            prompt = ANSWER_PROMPT
        chain = prompt | llm

        # Build the template variables for this invocation
        # When the caller did not supply a language, detect it from the question text.
        # This ensures the LLM sees the correct language for [action:...] label generation
        # even when the frontend does not pass an explicit language parameter.
        if not conversation_language_code:
            detected_lang = _detect_language(question[:500])
            if detected_lang:
                conversation_language_code = detected_lang
                conversation_language_name = _LANG_NAMES.get(detected_lang, detected_lang.upper())

        if is_quiz:
            prompt_vars = {
                "question": question,
                "conversation_language_code": conversation_language_code or "unknown",
                "conversation_language_name": conversation_language_name or "Unknown",
                "context": context,
                "chat_history": history_str,
                "welcome_messages": welcome_str,
                "raw_text": raw_text or "(no raw text available)",
                "page_summaries": page_summaries or "(no page summaries available)",
                "num_questions": num_questions,
            }
        else:
            # Both ANSWER_PROMPT and KEY_FACTS_PROMPT share the same variable set
            conv_name = conversation_name or "(unnamed conversation)"
            is_first_message = not chat_history or len(chat_history) == 0
            has_no_files = not welcome_messages or len(welcome_messages) == 0
            if is_first_message and has_no_files:
                no_file_context_instruction = (
                    "== FIRST REPLY — NO FILES UPLOADED ==\n"
                    "The user has NOT uploaded any files. This is their very first message and there is "
                    "no document context at all — Sections 1–4 above are empty.\n"
                    "MANDATORY: You MUST include [upload] exactly once, inline within a sentence, "
                    "somewhere in your reply — to invite the user to share relevant files.\n"
                    "Do NOT skip this. Do NOT put [upload] on its own line or as a heading.\n\n"
                )
            elif not is_first_message and has_no_files:
                no_file_context_instruction = (
                    "== NO FILES UPLOADED — GENERAL CHAT MODE ==\n"
                    "The user has NOT uploaded any files. Sections 1–4 above are empty.\n"
                    "Answer from your own general knowledge as you would in a standard chat assistant — "
                    "you can answer questions, explain concepts, brainstorm, and help with any topic "
                    "without requiring documents.\n"
                    "Do NOT fabricate document-specific details or pretend context exists.\n"
                    "You MAY suggest [upload] ONCE if the user's question would be meaningfully better "
                    "answered with a specific document they could realistically provide — but ONLY if it "
                    "adds clear, concrete value. NEVER repeat [upload] if it already appeared in a "
                    "previous assistant turn without a new upload since then.\n\n"
                )
            else:
                no_file_context_instruction = ""
            prompt_vars = {
                "question": question,
                "conversation_language_code": conversation_language_code or "unknown",
                "conversation_language_name": conversation_language_name or "Unknown",
                "source_document_language": _extract_source_language(welcome_messages, file_metadata),
                "context": context,
                "chat_history": history_str,
                "welcome_messages": welcome_str,
                "matched_pages": matched_pages,
                "chapter_context": chapter_context or "(no chapter structure detected)",
                "exif_metadata": exif_str,
                "conversation_name": conv_name,
                "conversation_id": conversation_id,
                "no_file_context_instruction": no_file_context_instruction,
                "wiki_message": (wiki_message or "").strip()
                or "(no internal wiki generated for this conversation)",
                "user_wiki_message": (user_wiki_message or "").strip()
                or "(no cross-conversation user wiki available)",
            }

        # Trim context sections if total prompt would exceed the per-request token limit
        prompt_vars = _trim_prompt_to_budget(prompt_vars, prompt)

        # Render the full prompt string and log it for debugging
        rendered_messages = prompt.format_messages(**prompt_vars)
        rendered_prompt = "\n\n---MSG---\n\n".join(
            f"[{m.type}]\n{m.content}" for m in rendered_messages
        )
        logger.info(
            f"📋 [FULL PROMPT] conversation={conversation_id} length={len(rendered_prompt)} chars"
        )

        # Send the rendered prompt to Sentry with full text as attachment
        # (breadcrumbs get [Filtered] by data scrubbing, attachments don't)
        with sentry_sdk.push_scope() as scope:
            scope.set_extra("conversation_id", conversation_id)
            scope.set_extra("question", question)
            scope.set_extra("prompt_length", len(rendered_prompt))
            if is_quiz:
                _mode = "quiz"
            elif is_key_facts:
                _mode = "key_facts"
            elif is_professor:
                _mode = "professor"
            else:
                _mode = "answer"
            scope.set_extra("mode", _mode)
            scope.add_attachment(
                bytes=rendered_prompt.encode("utf-8"),
                filename=f"prompt_{conversation_id}.txt",
                content_type="text/plain",
            )
            sentry_sdk.capture_message(
                f"LLM prompt for conversation {conversation_id}",
                level="info",
            )

        logger.info(
            f"🔗 Invoking LLM chain (matched_pages={len(matched_pages) if not is_quiz else 'N/A'} chars, exif={len(exif_str) if not is_quiz else 'N/A'} chars)..."
        )
        model_name = getattr(llm, "model", None) or getattr(llm, "model_name", None) or "unknown"
        operation = "rag.quiz" if is_quiz else ("rag.professor" if is_professor else "rag.answer")
        with sentry_sdk.start_span(op="llm.invoke", name=f"LLM {getattr(llm, 'model', 'unknown')}"):
            answer, usage_meta = traced_llm_call(
                chain=chain,
                params=prompt_vars,
                operation=operation,
                model=model_name,
                conversation_id=conversation_id,
                rendered_prompt=rendered_prompt,
            )
        # traced_llm_call returns (text, usage) — answer is already a string

        # Log the full question and model response for observability (visible in GCP Cloud Logging)
        logger.info(f"📝 [Q&A LOG] conversation={conversation_id} model={model_name}")
        logger.info(f"📝 [Q&A LOG] question={question}")
        logger.info(f"📝 [Q&A LOG] answer={answer[:500]}")

        # Token usage already logged by traced_llm_call; extract for Sentry span
        prompt_tokens = usage_meta.get("prompt_tokens", 0)
        completion_tokens = usage_meta.get("completion_tokens", 0)
        total_tokens = usage_meta.get("total_tokens", 0)
        cached = usage_meta.get("cached_tokens", 0)

        if prompt_tokens:
            if cached:
                logger.info(
                    f"💾 Prompt cache hit: {cached}/{prompt_tokens} tokens cached ({cached * 100 // max(prompt_tokens, 1)}%)"
                )
            else:
                logger.info(f"💾 Prompt cache miss: 0/{prompt_tokens} tokens cached")

            sentry_logger.info(
                "LLM invocation completed for conversation {conversation_id}",
                conversation_id=conversation_id,
                attributes={
                    "model": model_name,
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": completion_tokens,
                    "total_tokens": total_tokens,
                    "cached_tokens": cached,
                    "answer_length": len(answer),
                    "chunk_count": len(rows),
                    "is_quiz": is_quiz,
                    "is_professor": is_professor,
                },
            )

            rag_span.set_data("model", model_name)
            rag_span.set_data("prompt_tokens", prompt_tokens)
            rag_span.set_data("completion_tokens", completion_tokens)
            rag_span.set_data("total_tokens", total_tokens)

        logger.info(f"✅ Generated answer: {answer[:100]}...")

        # Build global citation map from previously cited chunks so citation
        # numbers are consistent across messages in the same conversation.
        prev_map: dict[str, int] = {}
        next_global = 1
        if previous_citations:
            for pc in previous_citations:
                chunk_id = pc.get("chunkId")
                global_num = pc.get("globalNumber")
                if chunk_id and isinstance(global_num, int):
                    prev_map[chunk_id] = global_num
                    next_global = max(next_global, global_num + 1)

        answer, citations = _renumber_citations_globally(answer, rows, prev_map, next_global)

        return {
            "answer": answer,
            "citations": citations,
        }
