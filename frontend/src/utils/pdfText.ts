/** Decode legacy Junicode/Wolne Lektury text-layer glyphs, not visual OCR. */
export function normalizePdfText(text: string): string {
  const ligatures: Record<string, string> = {
    'ﬁ': 'fi', 'ﬂ': 'fl', 'ﬀ': 'ff', 'ﬃ': 'ffi', 'ﬄ': 'ffl',
    'ǳ': 'dz', 'ǲ': 'Dz', 'Ǳ': 'DZ', 'ĳ': 'ij', 'Ĳ': 'IJ',
    '\ueeca': 'fr', '\ueecb': 'ft', '\ueecd': 'fy',
  }
  let result = text.replace(/[ﬁﬂﬀﬃﬄǳǲǱĳĲ\ueeca\ueecb\ueecd]/gu, char => ligatures[char])
  result = result.replace(/[\uf730-\uf739\uf761-\uf77a]/gu,
    char => String.fromCharCode(char.charCodeAt(0) - 0xf700))
  const legacyPolish = /[\p{Script=Latin}][గఝ]|[గఝ][\p{Script=Latin}]/u.test(result)
    && !/[\u0c00-\u0c16\u0c18-\u0c1c\u0c1e-\u0c7f]/u.test(result)
  if (legacyPolish) result = result.replace(/గ/g, 'j').replace(/ఝ/g, 'ł')
  // PDF line-end hyphenation is often reflowed to "word- continuation".
  return result.replace(/([\p{L}])-\s+([\p{Ll}])/gu, '$1$2')
}
