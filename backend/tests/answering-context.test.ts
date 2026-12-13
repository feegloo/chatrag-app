import { afterEach, describe, expect, it, vi } from 'vitest'
import { answerQuestion } from '../src/python/answering.js'

afterEach(() => vi.unstubAllGlobals())
describe('answer context transport', () => {
  it('passes wiki and full history without automatically attaching image paths to the Python answer pipeline', async () => {
    const fetch = vi.fn(async () => ({
      ok: true,
      json: async () => ({ answer: 'control', citations: [] }),
    }))
    vi.stubGlobal('fetch', fetch)
    const content = 'x'.repeat(5000) + 'END-OF-EPISODE'
    await answerQuestion({
      conversationId: 'conv',
      collectionName: 'collection',
      question: 'Continue',
      wikiMessage: 'WIKI-CONTROL',
      chatHistory: [{ role: 'assistant', content }],
      conversationImagePaths: ['/storage/conv/1.png', '/storage/conv/2.png', '/storage/conv/3.png'],
      storageDir: '/storage/conv',
    })
    const body = JSON.parse((fetch.mock.calls[0] as unknown as [string, { body: string }])[1].body)
    expect(body.wiki_message).toBe('WIKI-CONTROL')
    expect(body).not.toHaveProperty('conversation_image_paths')
    expect(body.chat_history[0].content).toBe(content)
  })
})
