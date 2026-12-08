"""Decode the legacy glyph values used by Junicode/Wolne Lektury PDFs."""

import re
import unicodedata

_LIGATURES = str.maketrans({
    'ﬁ': 'fi', 'ﬂ': 'fl', 'ﬀ': 'ff', 'ﬃ': 'ffi', 'ﬄ': 'ffl',
    'ǳ': 'dz', 'ǲ': 'Dz', 'Ǳ': 'DZ', 'ĳ': 'ij', 'Ĳ': 'IJ',
    '\ueeca': 'fr', '\ueecb': 'ft', '\ueecd': 'fy',
    **{chr(0xf700 + code): chr(code) for code in (*range(48, 58), *range(97, 123))},
})


def normalize_pdf_text(text: str) -> str:
    """Repair known glyph mappings while leaving genuine Telugu text intact."""
    result = text.translate(_LIGATURES)
    legacy_polish = any(
        char in {'గ', 'ఝ'} and any(
            'LATIN' in unicodedata.name(neighbor, '')
            for neighbor in result[max(0, index - 1):index] + result[index + 1:index + 2]
        )
        for index, char in enumerate(result)
    ) and not any('\u0c00' <= char <= '\u0c7f' and char not in {'గ', 'ఝ'} for char in result)
    if legacy_polish:
        result = result.replace('గ', 'j').replace('ఝ', 'ł')
    return re.sub(r'([^\W\d_])-\s+([^\W\d_])', r'\1\2', result, flags=re.UNICODE)
