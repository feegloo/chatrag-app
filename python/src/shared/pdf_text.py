"""Decode the legacy glyph values used by Junicode/Wolne Lektury PDFs."""

import re
import unicodedata

_LIGATURES = str.maketrans(
    {
        "ﬁ": "fi",
        "ﬂ": "fl",
        "ﬀ": "ff",
        "ﬃ": "ffi",
        "ﬄ": "ffl",
        "ǳ": "dz",
        "ǲ": "Dz",
        "Ǳ": "DZ",
        "ĳ": "ij",
        "Ĳ": "IJ",
        "\ueeca": "fr",
        "\ueecb": "ft",
        "\ueecd": "fy",
        **{chr(0xF700 + code): chr(code) for code in (*range(48, 58), *range(97, 123))},
    }
)


def normalize_pdf_text(text: str) -> str:
    """Repair known glyph mappings while leaving genuine Telugu text intact."""
    result = text.translate(_LIGATURES)
    legacy_polish = any(
        char in {"గ", "ఝ"}
        and any(
            "LATIN" in unicodedata.name(neighbor, "")
            for neighbor in result[max(0, index - 1) : index] + result[index + 1 : index + 2]
        )
        for index, char in enumerate(result)
    ) and not any("\u0c00" <= char <= "\u0c7f" and char not in {"గ", "ఝ"} for char in result)
    if legacy_polish:
        result = result.replace("గ", "j").replace("ఝ", "ł")
    return re.sub(r"([^\W\d_])-\s+([^\W\d_])", r"\1\2", result, flags=re.UNICODE)


def extract_native_pdf_page(page) -> str:
    """Restore spaces omitted after legacy glyphs using their PDF positions."""
    raw = page.get_text() or ""
    if not any(char in raw for char in ("గ", "ఝ", "\ueeca", "\ueecb", "\ueecd")):
        return raw
    if not any("JunicodeWL" in font[3] for font in page.get_fonts()):
        return raw
    lines = []
    for block in page.get_text("rawdict").get("blocks", []):
        for line in block.get("lines", []):
            previous = None
            output = []
            for span in line.get("spans", []):
                for char in span.get("chars", []):
                    if previous is not None:
                        old = previous["c"]
                        legacy = old in {"గ", "ఝ", "\ueeca", "\ueecb", "\ueecd"}
                        gap = char["bbox"][0] - previous["bbox"][2]
                        same_line = (
                            abs(char["origin"][1] - previous["origin"][1]) < span["size"] * 0.5
                        )
                        if (
                            legacy
                            and same_line
                            and gap > span["size"] * 0.15
                            and not char["c"].isspace()
                        ):
                            output.append(" ")
                    output.append(char["c"])
                    previous = char
            lines.append("".join(output))
    return "\n".join(lines)
