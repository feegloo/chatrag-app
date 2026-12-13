import { describe, expect, it } from 'vitest'
import { parseMessageContent } from '../../src/components/chat/parseContent'
describe('image reference action metadata', () => {
  it('keeps reference identifiers hidden and preserves the multi-image payload', () => {
    expect(parseMessageContent('[action:Wokulski i Wąsowska 🎨|ref:a.png,b.png]')).toEqual([
      { type: 'action', label: 'Wokulski i Wąsowska 🎨', refFileName: 'a.png,b.png' },
    ])
  })
  it('keeps next variant compatible and hides unresolved character annotations', () => {
    expect(parseMessageContent('[action:Generate next variant 🎨|ref:old.png]')[0])
      .toEqual({ type: 'action', label: 'Generate next variant 🎨', refFileName: 'old.png' })
    expect(parseMessageContent('[action:Wygeneruj obraz 🎨|characters:Wokulski]')[0])
      .toEqual({ type: 'action', label: 'Wygeneruj obraz 🎨', refFileName: undefined })
  })
})
