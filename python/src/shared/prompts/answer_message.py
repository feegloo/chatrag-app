"""User message of the answer prompt (sections 7-9), assembled in Python.

The system part (sections 1-5) is static text in ``answer_system/{pl,en}.txt``;
this module renders the dynamic part from the dict built by
``shared.answer_context.build_answer_data``. Every block is optional - a block
whose data is empty is left out entirely, header included.
"""

from __future__ import annotations

from collections.abc import Iterable

TEXTS: dict[str, dict[str, str]] = {
    "pl": {
        "task": "=== 7. ZADANIE ===",
        "context": "=== 8. KONTEKST ===",
        "start": "=== 9. START ===",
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
        "file": "== f) Plik: {title} ==",
        "author": "Autor: {value}",
        "type": "typ: {value}",
        "pages": "stron: {value}",
        "link": "Link: {value}",
        "metadata": "Metadane: {value}",
        "more_files": "[… i jeszcze plików: {n}]",
        "image_characters": "== h) Postacie na obrazach ==",
        "welcome": "== a) Welcome message ==",
        "wiki": "== b) Wiki ==",
        "wiki_truncated": "[ucięte - dalszej części wiki nie znasz]",
        "user_wiki": "== g) Mapa wiedzy użytkownika ==",
        "chapter": "== e) Pełny rozdział: {title} (s. {pages}) ==",
        "chapter_truncated_after": "[ucięte po s. {page} - dalszej części rozdziału nie znasz]",
        "chapter_truncated_inside": "[ucięte w trakcie s. {page} - dalszej części rozdziału nie znasz]",
        "full_pages": "== d) Pełne strony z fragmentami ==",
        "page_label": "[{file}, s. {page}]",
        "fragments": "== c) Dopasowane fragmenty (od najlepszego) ==",
        "fragment_page": "s. {page}",
        "in_chapter": "w rozdziale",
        "history": "== i) Historia rozmowy ==",
        "previous_actions": "== j) Wcześniejsze akcje ==",
    },
    "en": {
        "task": "=== 7. TASK ===",
        "context": "=== 8. CONTEXT ===",
        "start": "=== 9. START ===",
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
        "file": "== f) File: {title} ==",
        "author": "Author: {value}",
        "type": "type: {value}",
        "pages": "pages: {value}",
        "link": "Link: {value}",
        "metadata": "Metadata: {value}",
        "more_files": "[… and {n} more files]",
        "image_characters": "== h) Characters in images ==",
        "welcome": "== a) Welcome message ==",
        "wiki": "== b) Wiki ==",
        "wiki_truncated": "[truncated - you do not know the rest of the wiki]",
        "user_wiki": "== g) User knowledge map ==",
        "chapter": "== e) Full chapter: {title} (pp. {pages}) ==",
        "chapter_truncated_after": (
            "[truncated after p. {page} - you do not know the rest of the chapter]"
        ),
        "chapter_truncated_inside": (
            "[truncated in the middle of p. {page} - you do not know the rest of the chapter]"
        ),
        "full_pages": "== d) Full pages around the fragments ==",
        "page_label": "[{file}, p. {page}]",
        "fragments": "== c) Matched fragments (best first) ==",
        "fragment_page": "p. {page}",
        "in_chapter": "in chapter",
        "history": "== i) Conversation history ==",
        "previous_actions": "== j) Previous actions ==",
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
    pages = [
        _lines(t["page_label"].format(file=p["file_title"], page=p["page"]), p["text"])
        for p in items
    ]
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
                f"cosine similarity {f['cosine']}",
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
    """Sections 7-9: the user prompt, the context blocks a)-j) and the prompt again.

    The context follows the legend in section 2 of the system message, letter by
    letter: overview of the whole (welcome, wiki), the material's text (fragments,
    their pages, the chapter), the file with the only link, then the conversation
    (user wiki, image characters, history, previous actions). The checklist is
    static and lives in section 6 of the system message.
    """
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
            _block(t["welcome"], data.get("welcome_message")),  # a)
            _block(  # b)
                t["wiki"],
                data.get("wiki"),
                t["wiki_truncated"] if data.get("wiki_truncated") else None,
            ),
            _fragments(data, t),  # c)
            _full_pages(data, t),  # d)
            _chapter(data, t),  # e)
            *_files(data, t),  # f)
            _block(t["user_wiki"], data.get("user_wiki")),  # g)
            _block(t["image_characters"], data.get("image_characters")),  # h)
            _history(data, t),  # i)
            _previous_actions(data, t),  # j)
        ]
    )
    start = _join([t["start"], prompt_line])
    return _join([task, context, start]) + "\n"
