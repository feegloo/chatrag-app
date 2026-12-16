import { beforeEach, describe, expect, it, vi } from 'vitest'
const state = vi.hoisted(() => ({
  count: 0, files: [{ storage_key: 'namespace/book.pdf' }] as Array<{ storage_key: string }>,
}))
vi.mock('../src/config.js', () => ({ config: { workerMode: 'cloud_run', pythonServerUrl: 'http://offline' } }))
vi.mock('../src/db.js', () => ({ query: vi.fn(async () => ({ rows: state.files })) }))
import { ensureCollectionIndexed } from '../src/python/reindex.js'
beforeEach(() => {
  state.count = 0
  state.files = [{ storage_key: 'namespace/book.pdf' }]
  vi.stubGlobal('fetch', vi.fn(async () => ({ ok: true, json: async () => ({ count: state.count }) })))
})
describe('persistent vector index guard', () => {
  it('does not silently regenerate missing embeddings for stored files', async () => {
    await expect(ensureCollectionIndexed('conversation', 'collection', 'namespace')).rejects.toThrow('Restore its vectors')
    expect(fetch).toHaveBeenCalledTimes(1)
    expect(fetch).toHaveBeenCalledWith('http://offline/collection-count/collection')
  })
  it('preserves an existing index without a restore or reindex', async () => {
    state.count = 100
    await expect(ensureCollectionIndexed('conversation', 'collection')).resolves.toBe(false)
    expect(fetch).toHaveBeenCalledTimes(1)
  })
  it('permits a new conversation with no documents', async () => {
    state.files = []
    await expect(ensureCollectionIndexed('conversation', 'collection')).resolves.toBe(false)
    expect(fetch).toHaveBeenCalledTimes(1)
  })
})
