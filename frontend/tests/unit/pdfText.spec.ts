import { describe, it, expect } from 'vitest'
import { normalizePdfText } from '../../src/utils/pdfText'

describe('PDF legacy glyphs', () => {
  it('repairs the Polish citation without removing accents', () => {
    expect(normalizePdfText('గaką? naగwiększą ha\ueecbuగe so\ueecd ǳiś ﬁgura prze- glądać'))
      .toBe('jaką? największą haftuje sofy dziś figura przeglądać')
  })
  it('decodes small caps in the chapter title', () => {
    expect(normalizePdfText('U\uf77a\uf775\uf770\uf765ఝ\uf76e\uf769\uf765\uf76e\uf769\uf765'))
      .toBe('Uzupełnienie')
  })
  it('preserves actual Telugu and ordinary Polish', () => {
    expect(normalizePdfText('తెలుగు గ ఝ')).toBe('తెలుగు గ ఝ')
    expect(normalizePdfText('Żółć, źdźbło, łódź, piękna książka')).toBe('Żółć, źdźbło, łódź, piękna książka')
  })
})
