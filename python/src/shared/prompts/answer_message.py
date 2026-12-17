"""User message of the answer prompt (sections 6-8), assembled in Python.

The system part (sections 1-5) is static text in ``answer_system/{pl,en}.txt``;
this module renders the dynamic part from the dict built by
``shared.answer_context.build_answer_data``. Every block is optional - a block
whose data is empty is left out entirely, header included.
"""

from __future__ import annotations

from collections.abc import Iterable

TEXTS: dict[str, dict[str, str]] = {
    "pl": {
        "task": "=== 6. ZADANIE ===",
        "context": "=== 7. KONTEKST ===",
        "start": "=== 8. START ===",
        "prompt": "Prompt użytkownika: „{q}”",
        "languages": "Język rozmowy: {conversation} · język materiału: {source}",
        "conversation_name": "Rozmowa: {name}",
        "first_reply_without_files": (
            "To pierwsza wiadomość, a rozmowa nie ma żadnych plików: wstaw [upload] dokładnie "
            "raz, w zdaniu (nie w osobnej linii ani w nagłówku)."
        ),
        "chat_without_files": (
            "Rozmowa nie ma plików: odpowiadaj z wiedzy ogólnej jak zwykły asystent i nie udawaj "
            "kontekstu dokumentów; [upload] tylko na zasadach z sekcji 4."
        ),
        "file": "== Plik: {title} ==",
        "author": "Autor: {value}",
        "type": "typ: {value}",
        "pages": "stron: {value}",
        "link": "Link: {value}",
        "metadata": "Metadane: {value}",
        "pdf_links": "Linki w dokumencie: {value}",
        "more_files": "[… i jeszcze plików: {n}]",
        "image_characters": "== Postacie na obrazach ==",
        "welcome": "== Welcome message ==",
        "wiki": "== Wiki ==",
        "wiki_truncated": "[ucięte - dalszej części wiki nie znasz]",
        "user_wiki": "== Mapa wiedzy użytkownika ==",
        "chapter": "== Pełny rozdział: {title} (s. {pages}) ==",
        "chapter_truncated_after": "[ucięte po s. {page} - dalszej części rozdziału nie znasz]",
        "chapter_truncated_inside": "[ucięte w trakcie s. {page} - dalszej części rozdziału nie znasz]",
        "full_pages": "== Pełne strony ==",
        "page_label": "[{file}, s. {page}]",
        "fragments": "== Dopasowane fragmenty (od najlepszego) ==",
        "fragment_page": "s. {page}",
        "in_chapter": "w rozdziale",
        "history": "== Historia rozmowy ==",
        "previous_actions": "== Wcześniejsze akcje ==",
        "checklist": (
            "Zanim wyślesz odpowiedź, sprawdź:\n"
            "- język: cała odpowiedź i wszystkie etykiety są w języku: {conversation};\n"
            "- głos: brzmi jak autor materiału, nie jak asystent, i zaczyna się od treści;\n"
            "- precyzja: fakty, nazwy i liczby pochodzą z kontekstu, wiedza ogólna jest "
            "zasygnalizowana, nie ma zmyślonych cytatów, a nowe wydarzenia zgadzają się z kanonem "
            "i wiedzą postaci;\n"
            "- forma: cytowania [source:N], tylko zwykły myślnik „-” (nigdy em dash ani en dash), każda "
            "kwestia dialogu od „- ” w osobnym akapicie, konkretny tytuł nowego rozdziału, kolory "
            "i pogrubienia z umiarem;\n"
            "- koniec: dokładnie 7 przycisków [action:...] w jednej linii - 1-2 bez emoji, 3-7 z "
            "emoji, nic powtórzonego (chyba że prompt prosi o obraz)."
        ),
    },
    "en": {
        "task": "=== 6. TASK ===",
        "context": "=== 7. CONTEXT ===",
        "start": "=== 8. START ===",
        "prompt": 'User prompt: "{q}"',
        "languages": "Conversation language: {conversation} · material language: {source}",
        "conversation_name": "Conversation: {name}",
        "first_reply_without_files": (
            "This is the first message and the conversation has no files: insert [upload] exactly "
            "once, inside a sentence (not on its own line or as a heading)."
        ),
        "chat_without_files": (
            "The conversation has no files: answer from general knowledge like an ordinary "
            "assistant and do not pretend there is document context; [upload] only under the "
            "rules in section 4."
        ),
        "file": "== File: {title} ==",
        "author": "Author: {value}",
        "type": "type: {value}",
        "pages": "pages: {value}",
        "link": "Link: {value}",
        "metadata": "Metadata: {value}",
        "pdf_links": "Links in the document: {value}",
        "more_files": "[… and {n} more files]",
        "image_characters": "== Characters in images ==",
        "welcome": "== Welcome message ==",
        "wiki": "== Wiki ==",
        "wiki_truncated": "[truncated - you do not know the rest of the wiki]",
        "user_wiki": "== User knowledge map ==",
        "chapter": "== Full chapter: {title} (pp. {pages}) ==",
        "chapter_truncated_after": (
            "[truncated after p. {page} - you do not know the rest of the chapter]"
        ),
        "chapter_truncated_inside": (
            "[truncated in the middle of p. {page} - you do not know the rest of the chapter]"
        ),
        "full_pages": "== Full pages ==",
        "page_label": "[{file}, p. {page}]",
        "fragments": "== Matched fragments (best first) ==",
        "fragment_page": "p. {page}",
        "in_chapter": "in chapter",
        "history": "== Conversation history ==",
        "previous_actions": "== Previous actions ==",
        "checklist": (
            "Before sending, check:\n"
            "- language: the whole answer and every label are in: {conversation};\n"
            "- voice: it sounds like the material's author, not like an assistant, and starts "
            "with the substance;\n"
            "- precision: facts, names and numbers come from the context, general knowledge is "
            "signalled, no quote is invented, and new events agree with canon and what the "
            "characters know;\n"
            '- form: [source:N] citations, only a plain hyphen "-" (never an em dash or en dash), every line '
            'of dialogue starting with "- " in its own paragraph, a specific title for a new '
            "chapter, colours and bold used with restraint;\n"
            "- ending: exactly 7 [action:...] buttons on one line - 1-2 without emoji, 3-7 with "
            "emoji, nothing repeated (unless the prompt asks for an image)."
        ),
    },
}

MAX_FILES_LISTED = 50


def _lines(*parts: str | None) -> str:
    return "\n".join(p for p in parts if p)


def _block(header: str, body: str | None, *extra: str | None) -> str | None:
    return _lines(header, body, *extra) if body else None


def _join(blocks: Iterable[str | None]) -> str:
    return "\n\n".join(b for b in blocks if b)


def _files(data: dict, t: dict) -> list[str]:
    files = data.get("files") or []
    blocks = []
    for f in files[:MAX_FILES_LISTED]:
        facts = " · ".join(
            part
            for part in (
                t["author"].format(value=f["author"]) if f.get("author") else None,
                t["type"].format(value=f["file_type"]),
                t["pages"].format(value=f["pages"]) if f.get("pages") else None,
            )
            if part
        )
        blocks.append(
            _lines(
                t["file"].format(title=f["file_title"]),
                facts,
                t["link"].format(value=f["file_url"]) if f.get("file_url") else None,
                t["metadata"].format(value=f["metadata"]) if f.get("metadata") else None,
                t["pdf_links"].format(value=f["pdf_hyperlinks"]) if f.get("pdf_hyperlinks") else None,
            )
        )
    if len(files) > MAX_FILES_LISTED:
        blocks.append(t["more_files"].format(n=len(files) - MAX_FILES_LISTED))
    return blocks


def _chapter(data: dict, t: dict) -> str | None:
    chapter = data.get("chapter")
    if not chapter:
        return None
    if chapter.get("truncated_after"):
        note = t["chapter_truncated_after"].format(page=chapter["truncated_after"])
    elif chapter.get("truncated_inside"):
        note = t["chapter_truncated_inside"].format(page=chapter["truncated_inside"])
    else:
        note = None
    header = t["chapter"].format(title=chapter["title"], pages=chapter["page_range"])
    return _lines(header, chapter["text"], note)


def _full_pages(data: dict, t: dict) -> str | None:
    items = (data.get("full_pages") or {}).get("items") or []
    if not items:
        return None
    pages = []
    for p in items:
        label = t["page_label"].format(file=p["file_title"], page=p["page"])
        if p.get("file_url"):
            label += f" {p['file_url']}#page={p['page']}"
        pages.append(_lines(label, p["text"]))
    return _lines(t["full_pages"], "\n\n".join(pages))


def _fragments(data: dict, t: dict) -> str | None:
    items = (data.get("fragments") or {}).get("items") or []
    if not items:
        return None
    blocks = []
    for f in items:
        head = " · ".join(
            part
            for part in (
                f"[source:{f['n']}] {f['file_title']}",
                t["fragment_page"].format(page=f["page"]) if f.get("page") else None,
                f.get("chapter_title"),
                t["in_chapter"] if f.get("in_chapter") else None,
                f"HNSW {f['hnsw']}",
                f"cosine {f['cosine']}" if f.get("cosine") else None,
            )
            if part
        )
        blocks.append(_lines(head, f["text"]))
    return _lines(t["fragments"], "\n\n".join(blocks))


def _history(data: dict, t: dict) -> str | None:
    items = (data.get("history") or {}).get("items") or []
    if not items:
        return None
    blocks = [
        _lines(f"[{m['role']}{' · ' + m['time'] if m.get('time') else ''}]", m["text"])
        for m in items
    ]
    return _lines(t["history"], "\n\n".join(blocks))


def _previous_actions(data: dict, t: dict) -> str | None:
    items = (data.get("previous_actions") or {}).get("items") or []
    return _lines(t["previous_actions"], *(f"- {a}" for a in items)) if items else None


def build_user_message(data: dict, language: str) -> str:
    """Sections 6-8: the user prompt, the context blocks, the checklist and the prompt again."""
    t = TEXTS["pl" if language == "pl" else "en"]
    prompt_line = t["prompt"].format(q=data["user_prompt"])
    task = _lines(
        t["task"],
        "",
        prompt_line,
        "",
        t["languages"].format(
            conversation=data["conversation_language"], source=data["source_language"]
        ),
        t["conversation_name"].format(name=data["conversation_name"])
        if data.get("conversation_name")
        else None,
        t["first_reply_without_files"] if data.get("first_reply_without_files") else None,
        t["chat_without_files"] if data.get("chat_without_files") else None,
    )
    context = _join(
        [
            t["context"],
            *_files(data, t),
            _block(t["image_characters"], data.get("image_characters")),
            _block(t["welcome"], data.get("welcome_message")),
            _block(
                t["wiki"],
                data.get("wiki"),
                t["wiki_truncated"] if data.get("wiki_truncated") else None,
            ),
            _block(t["user_wiki"], data.get("user_wiki")),
            _chapter(data, t),
            _full_pages(data, t),
            _fragments(data, t),
            _history(data, t),
            _previous_actions(data, t),
        ]
    )
    start = _join(
        [
            t["start"],
            t["checklist"].format(conversation=data["conversation_language"]),
            prompt_line,
        ]
    )
    return _join([task, context, start]) + "\n"
