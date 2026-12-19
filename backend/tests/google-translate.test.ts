import { beforeEach, describe, expect, it, vi } from 'vitest'
const state = vi.hoisted(() => ({ request: vi.fn() }))
vi.mock('google-auth-library', () => ({ GoogleAuth: class { request = state.request } }))
import { googleTranslate, googleDetectLanguage } from '../src/utils/google-translate.js'

beforeEach(() => state.request.mockReset())
describe('Basic Translation REST compatibility', () => {
  it('preserves order, text format and the optional source language', async () => {
    state.request.mockResolvedValue({ data: { data: { translations: [{ translatedText: 'One' }, { translatedText: 'Two' }] } } })
    expect(await googleTranslate(['Jeden', 'Dwa'], 'en', 'pl')).toEqual(['One', 'Two'])
    expect(state.request).toHaveBeenCalledWith(expect.objectContaining({ method: 'POST', url: 'https://translation.googleapis.com/language/translate/v2', data: { q: ['Jeden', 'Dwa'], target: 'en', source: 'pl', format: 'text' } }))
  })
  it('preserves HTML translation for captions and omits an unspecified source', async () => {
    state.request.mockResolvedValue({ data: { data: { translations: [{ translatedText: '<p>Hello</p>' }] } } })
    expect(await googleTranslate(['<p>Cześć</p>'], 'en', undefined, 'html')).toEqual(['<p>Hello</p>'])
    expect(state.request.mock.calls[0][0].data).toEqual({ q: ['<p>Cześć</p>'], target: 'en', format: 'html' })
  })
  it('rejects incomplete translations instead of associating them with the wrong messages', async () => {
    state.request.mockResolvedValue({ data: { data: { translations: [] } } })
    await expect(googleTranslate(['Text'], 'pl')).rejects.toThrow('Invalid translation response')
  })
  it('reads the nested detection response and retains the 500 character input limit', async () => {
    state.request.mockResolvedValue({ data: { data: { detections: [[{ language: 'pl', confidence: 0.99 }]] } } })
    expect(await googleDetectLanguage('a'.repeat(600))).toEqual({ language: 'pl', confidence: 0.99 })
    expect(state.request.mock.calls[0][0].data.q).toHaveLength(500)
  })
  it('propagates authentication/service errors to the existing route error handler', async () => {
    const failure = new Error('Service unavailable')
    state.request.mockRejectedValueOnce(failure)
    let caught: unknown
    try { await googleTranslate(['Text'], 'pl') } catch (error) { caught = error }
    expect(caught).toBe(failure)
  })
})
