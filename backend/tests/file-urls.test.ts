import { afterEach, describe, expect, it, vi } from 'vitest'
import { promptFiles, publicOrigin, storageFileUrl } from '../src/utils/file-urls.js'
import { answerQuestion } from '../src/python/answering.js'

afterEach(() => vi.unstubAllGlobals())

const RUN_HOST = 'chatrag-533524623308.europe-west1.run.app'

describe('file links for the answer prompt', () => {
  it('builds the same URL as the frontend, from the original name', () => {
    expect(storageFileUrl(`https://${RUN_HOST}`, '7oGhclnz27qE0gwf', 'Lalka prus.pdf')).toBe(
      `https://${RUN_HOST}/api/storage/7oGhclnz27qE0gwf/Lalka%20prus.pdf`,
    )
  })

  it('never uses the stored (hashed) name in the URL', () => {
    const [file] = promptFiles(
      [{ original_name: 'Lalka prus.pdf', stored_name: 'Lalka prus_2CkD1A7YJ4JIle68.pdf' }],
      '7oGhclnz27qE0gwf',
      `https://${RUN_HOST}`,
    )
    expect(file.url).toBe(`https://${RUN_HOST}/api/storage/7oGhclnz27qE0gwf/Lalka%20prus.pdf`)
    expect(file.stored_name).toBe('Lalka prus_2CkD1A7YJ4JIle68.pdf')
  })

  it('prefers PUBLIC_BASE_URL', () => {
    expect(publicOrigin({ headers: { host: 'evil.example' } }, 'https://chatrag.app/')).toBe('https://chatrag.app')
  })

  it('uses X-Forwarded-Proto behind Cloud Run', () => {
    expect(publicOrigin({ headers: { 'x-forwarded-proto': 'https', host: RUN_HOST } }, '')).toBe(`https://${RUN_HOST}`)
    expect(publicOrigin({ headers: { 'x-forwarded-proto': 'https,http' }, host: RUN_HOST }, '')).toBe(
      `https://${RUN_HOST}`,
    )
  })

  it('defaults to https for public hosts and http for localhost', () => {
    expect(publicOrigin({ headers: { host: RUN_HOST } }, '')).toBe(`https://${RUN_HOST}`)
    expect(publicOrigin({ headers: { host: 'localhost:3000' } }, '')).toBe('http://localhost:3000')
  })

  it('omits links when the host is missing or malformed', () => {
    expect(publicOrigin({ headers: {} }, '')).toBeNull()
    expect(publicOrigin({ headers: { host: 'bad host/x' } }, '')).toBeNull()
    expect(promptFiles([{ original_name: 'a.pdf', stored_name: 'a_x.pdf' }], 'c', null)[0].url).toBeNull()
  })

  it('sends uploaded_files to the Python answer endpoint', async () => {
    const fetch = vi.fn(async () => ({ ok: true, json: async () => ({ answer: 'ok', citations: [] }) }))
    vi.stubGlobal('fetch', fetch)
    const uploadedFiles = promptFiles(
      [{ original_name: 'Lalka prus.pdf', stored_name: 'Lalka prus_2CkD1A7YJ4JIle68.pdf' }],
      '7oGhclnz27qE0gwf',
      `https://${RUN_HOST}`,
    )
    await answerQuestion({ conversationId: '7oGhclnz27qE0gwf', collectionName: 'c', question: 'q', uploadedFiles })
    const body = JSON.parse((fetch.mock.calls[0] as unknown as [string, { body: string }])[1].body)
    expect(body.uploaded_files).toEqual(uploadedFiles)
  })
})
