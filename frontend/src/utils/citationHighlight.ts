import { normalizePdfText } from './pdfText'

/** Match citations against the viewer's text while preserving its original glyphs. */
export function findCitationHighlight(citation: string, pageText: string): string {
  const legacyPolish = /[గఝ\uf730-\uf77a]/u.test(citation + pageText)
  function normalize(text: string) {
    const chars: string[] = []
    const offsets: number[] = []
    let offset = 0
    for (const original of text) {
      for (const char of normalizePdfText(original).normalize('NFKD').toLowerCase()) {
        if (/^[\p{L}\p{N}]$/u.test(char) && !(legacyPolish && /[jగłఝ]/u.test(char))) {
          chars.push(char)
          offsets.push(offset)
        }
      }
      offset += original.length
    }
    return { chars, offsets }
  }
  const normalizedQuery = normalize(citation.slice(0, 6000))
  const query = normalizedQuery.chars
  const page = normalize(pageText.slice(0, 16000))
  // Match the longest shared passage, skipping damaged headings and differing footnotes.
  const lengths = new Uint16Array(page.chars.length + 1)
  let longest = 0
  let end = 0
  let queryEnd = 0
  for (let queryIndex = 0; queryIndex < query.length; queryIndex++) {
    const char = query[queryIndex]
    for (let index = page.chars.length; index > 0; index--) {
      lengths[index] = char === page.chars[index - 1] ? lengths[index - 1] + 1 : 0
      if (lengths[index] > longest) {
        longest = lengths[index]
        end = index
        queryEnd = queryIndex + 1
      }
    }
  }
  let start = end - longest
  let queryStart = queryEnd - longest
  // A shared suffix/prefix inside a different word is not a citation match.
  const isLetter = (char: string) => /[\p{L}\p{N}]/u.test(char)
  const beginsInsideWord = (index: number) => index > 0 &&
    isLetter(citation[normalizedQuery.offsets[index] - 1] || '') &&
    normalizedQuery.offsets[index] !== normalizedQuery.offsets[index - 1]
  while (queryStart < queryEnd && beginsInsideWord(queryStart)) {
    queryStart++
    start++
  }
  const endsInsideWord = (index: number) => index > 0 && index < query.length &&
    isLetter(citation[normalizedQuery.offsets[index - 1] + 1] || '')
  while (queryEnd > queryStart && endsInsideWord(queryEnd)) {
    queryEnd--
    end--
  }
  if (end - start < 30) return ''
  const startOffset = page.offsets[start]
  const lastOffset = page.offsets[end - 1]
  const lastCharacter = String.fromCodePoint(pageText.codePointAt(lastOffset)!)
  return pageText.slice(startOffset, lastOffset + lastCharacter.length).trim()
}
