/** Match citations against the viewer's text while preserving its original glyphs. */
export function findCitationHighlight(citation: string, pageText: string): string {
  const brokenJ = citation.includes('గ') || pageText.includes('గ')
  function normalize(text: string) {
    const chars: string[] = []
    const offsets: number[] = []
    let offset = 0
    for (const original of text) {
      for (const char of original.normalize('NFKD').toLowerCase()) {
        if (/^[\p{L}\p{N}]$/u.test(char) && !(brokenJ && (char === 'j' || char === 'గ'))) {
          chars.push(char)
          offsets.push(offset)
        }
      }
      offset += original.length
    }
    return { chars, offsets }
  }
  const query = normalize(citation.slice(0, 6000)).chars
  const page = normalize(pageText.slice(0, 16000))
  // Match the longest shared passage, skipping damaged headings and differing footnotes.
  const lengths = new Uint16Array(page.chars.length + 1)
  let longest = 0
  let end = 0
  for (const char of query) {
    for (let index = page.chars.length; index > 0; index--) {
      lengths[index] = char === page.chars[index - 1] ? lengths[index - 1] + 1 : 0
      if (lengths[index] > longest) {
        longest = lengths[index]
        end = index
      }
    }
  }
  if (longest < 30) return ''
  const startOffset = page.offsets[end - longest]
  const lastOffset = page.offsets[end - 1]
  const lastCharacter = String.fromCodePoint(pageText.codePointAt(lastOffset)!)
  return pageText.slice(startOffset, lastOffset + lastCharacter.length).trim()
}
