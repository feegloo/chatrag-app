import { describe, expect, it } from 'vitest'
import { findCitationHighlight } from '../../src/utils/citationHighlight'

describe('PDF citation highlighting', () => {
  it('skips damaged headings', () => {
    const passage = 'Prawie w tej samej chwili, kiedy Rzecki studiował licytację domu Łęckich'
    expect(findCitationHighlight('Koniec U\uf77a\uf775 ' + passage.replaceAll('j', 'గ'),
      'Unrelated text. Uzupełnienie\n' + passage)).toBe(passage)
  })
  it('matches multiple sentences and preserves line breaks', () => {
    const page = 'Ponieważ Wokulskiemu było pilno, pożegnał proboszcza.\nPoszedł z Węgieł-\nkiem w stronę ruin'
    const citation = 'Ponieważ Wokulskiemu było pilno, pożegnał proboszcza. Poszedł z Węgiełkiem w stronę ruin'
    expect(findCitationHighlight(citation, page)).toBe(page)
  })
  it('preserves ligatures in the search query', () => {
    const page = 'Cała jego ﬁgura przeglądała się w lustrze ustawionym przy oknie'
    expect(findCitationHighlight(page.replace('ﬁ', 'fi'), page)).toBe(page)
  })
  it('rejects short accidental matches', () => {
    expect(findCitationHighlight('Wokulski', 'Wokulski mieszkał w Warszawie.')).toBe('')
  })
  it('does not highlight a shared prefix of a different word', () => {
    const shared = 'Panna Izabela odłożyła książkę na stolik '
    expect(findCitationHighlight(shared + 'malowanie', shared + 'malutki')).toBe(shared.trim())
  })
  it('uses the PDF substring even when its text layer drops legacy letters', () => {
    const citation = 'Z całej jego figury przeglądała niezmierna siła oraz poczucie zdrowia'
    const page = 'Z całe ego ﬁgury przeglądała niezmierna siła oraz poczucie zdrowia '
    expect(findCitationHighlight(citation, page)).toBe(page.slice(0, -2))
  })

})
