"""A small Mustache subset for prompt templates, without HTML escaping.

Supported: ``{{name}}``, ``{{.}}``, sections ``{{#name}}…{{/name}}`` and inverted
sections ``{{^name}}…{{/name}}``. A section repeats for a list, renders once with
a dict pushed onto the context, renders once for any other truthy value and is
skipped for empty or falsy values. A line holding only a section tag disappears
together with its line break, as in the Mustache spec.

Values are inserted as-is and never parsed again, so document text containing
``{{…}}`` (e.g. Mermaid hexagon nodes) or HTML tags stays intact. That is why the
prompt does not use a generic Mustache library, which would HTML-escape values.
"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Any

_TAG = re.compile(r"{{\s*([#^/]?)\s*([^}]+?)\s*}}")
_STANDALONE_SECTION_LINE = re.compile(r"(?m)^[ \t]*({{\s*[#^/][^}]*}})[ \t]*\n")


class TemplateError(ValueError):
    """Raised for unbalanced sections."""


@lru_cache(maxsize=32)
def _parse(template: str) -> tuple:
    template = _STANDALONE_SECTION_LINE.sub(r"\1", template)
    stack: list[tuple[str, list]] = [("<root>", [])]
    pos = 0
    for match in _TAG.finditer(template):
        if match.start() > pos:
            stack[-1][1].append(("text", template[pos : match.start()]))
        kind, name = match.group(1), match.group(2).strip()
        if kind in ("#", "^"):
            node = ("section" if kind == "#" else "inverted", name, [])
            stack[-1][1].append(node)
            stack.append((name, node[2]))
        elif kind == "/":
            if stack[-1][0] != name:
                raise TemplateError(f"section {stack[-1][0]!r} closed by {name!r}")
            stack.pop()
        else:
            stack[-1][1].append(("var", name))
        pos = match.end()
    stack[-1][1].append(("text", template[pos:]))
    if len(stack) != 1:
        raise TemplateError(f"unclosed section {stack[-1][0]!r}")
    return _freeze(stack[0][1])


def _freeze(nodes: list) -> tuple:
    return tuple(
        (n[0], n[1], _freeze(n[2])) if n[0] in ("section", "inverted") else n for n in nodes
    )


def _lookup(context: list[Any], name: str) -> Any:
    if name == ".":
        return context[-1]
    for scope in reversed(context):
        if isinstance(scope, dict) and name in scope:
            return scope[name]
    return None


def _render(nodes: tuple, context: list[Any], out: list[str]) -> None:
    for node in nodes:
        kind = node[0]
        if kind == "text":
            out.append(node[1])
        elif kind == "var":
            value = _lookup(context, node[1])
            if value is not None:
                out.append(str(value))
        elif kind == "section":
            value = _lookup(context, node[1])
            if isinstance(value, (list, tuple)):
                for item in value:
                    _render(node[2], context + [item], out)
            elif value:
                _render(node[2], context + [value] if isinstance(value, dict) else context, out)
        elif kind == "inverted" and not _lookup(context, node[1]):
            _render(node[2], context, out)


def render(template: str, data: dict) -> str:
    """Render ``template`` with ``data``; runs of 3+ newlines collapse to one blank line."""
    out: list[str] = []
    _render(_parse(template), [data], out)
    return re.sub(r"\n{3,}", "\n\n", "".join(out))


def placeholders(template: str) -> set[str]:
    """All tag names used in a template (for contract tests)."""
    return {m.group(2).strip() for m in _TAG.finditer(template)}
