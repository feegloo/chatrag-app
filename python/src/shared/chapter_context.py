"""Expand vector matches into chapter context without an LLM or database call."""

import json
import re
from pathlib import Path

from .chapters import chapters_from_serializable


def extract_chapter_context(storage_dir, rows, max_chars=60_000):
    if not storage_dir or not rows:
        return ""
    path = Path(storage_dir) / "_chapters.json"
    if not path.exists():
        return ""
    data = json.loads(path.read_text(encoding="utf-8"))
    scores = {}
    for rank, row in enumerate(rows):
        number, name = row.get("chapter_number"), row.get("file_name")
        if number is not None and name:
            key = (name, number)
            scores[key] = scores.get(key, 0) + 1 / (rank + 1)
    if not scores:
        return ""
    name, number = max(scores, key=scores.get)
    chapters = chapters_from_serializable(data.get(name, []))
    target = next((c for c in chapters if c.number == number), None)
    if target is None:
        return ""
    combined = target.text
    if not combined:
        # Preserve old bookmark-based indexes whose artifacts contain only ranges.
        raw_path = Path(storage_dir) / "_raw_text.json"
        if not raw_path.exists():
            return ""
        raw = json.loads(raw_path.read_text(encoding="utf-8")).get(name, "")
        headers = list(re.finditer(r"^# Page (\d+)\s*$", raw, re.M))
        parts = []
        for i, header in enumerate(headers):
            if target.start_page <= int(header[1]) <= target.end_page:
                end = headers[i + 1].start() if i + 1 < len(headers) else len(raw)
                parts.append(raw[header.start() : end].strip())
        combined = "\n\n".join(parts)
    if not combined:
        return ""
    if len(combined) > max_chars:
        combined = combined[:max_chars] + "\n\n[... chapter truncated]"
    volume = f"{target.volume}, " if target.volume else ""
    return (
        f'[Full Chapter {target.number}: "{target.chapter_name or target.title}" '
        f"of {name}, {volume}pages {target.start_page}-{target.end_page}]\n\n{combined}"
    )
