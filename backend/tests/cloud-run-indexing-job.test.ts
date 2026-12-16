import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const state = vi.hoisted(() => ({
  save: vi.fn(async (_data: Buffer, _options: unknown) => {}),
  token: 'offline-access-token' as string | null,
  fetch: vi.fn(async (_url: string, _options: RequestInit) => ({ ok: true, status: 200 })),
}))

vi.mock('@google-cloud/storage', () => ({
  Storage: class {
    authClient = { getAccessToken: async () => state.token }
    bucket() { return { file: () => ({ save: state.save }) } }
  },
}))
vi.mock('../src/config.js', () => ({ config: { gcsBucket: 'offline-bucket' } }))
vi.mock('../src/db.js', () => ({ query: vi.fn() }))

import { publishIndexingJob } from '../src/indexing-jobs.js'

const input = {
  conversationId: 'conversation', collectionName: 'collection',
  filePaths: ['gs://offline-bucket/file.pdf'], storageNamespace: 'namespace',
  metadata: { user_language: 'pl' },
}

beforeEach(() => {
  state.save.mockClear()
  state.fetch.mockReset().mockResolvedValue({ ok: true, status: 200 })
  state.token = 'offline-access-token'
  vi.stubGlobal('fetch', state.fetch)
  vi.stubEnv('INDEXING_RUN_JOB', 'projects/offline/locations/europe-west1/jobs/index')
})
afterEach(() => { vi.unstubAllEnvs(); vi.unstubAllGlobals() })

describe('Cloud Run indexing dispatch', () => {
  it('stores the existing manifest contract and passes its location to the job', async () => {
    const id = await publishIndexingJob(input)
    const manifest = JSON.parse(state.save.mock.calls[0][0].toString())
    expect(manifest).toMatchObject({
      jobId: id, conversationId: input.conversationId, collectionName: input.collectionName,
      fileName: input.filePaths, storageNamespace: 'namespace', metadata: { user_language: 'pl' },
    })
    expect(state.fetch).toHaveBeenCalledWith(
      'https://run.googleapis.com/v2/projects/offline/locations/europe-west1/jobs/index:run',
      expect.objectContaining({ method: 'POST' }),
    )
    const request = JSON.parse(state.fetch.mock.calls[0][1].body as string)
    expect(request.overrides.containerOverrides[0].env).toEqual([
      { name: 'INDEX_JOB_MANIFEST', value: `indexing-manifests/${id}.json` },
    ])
  })
  it('rejects missing Cloud Run configuration before saving a manifest', async () => {
    vi.stubEnv('INDEXING_RUN_JOB', '')
    await expect(publishIndexingJob(input)).rejects.toThrow('INDEXING_RUN_JOB is required')
    expect(state.save).not.toHaveBeenCalled()
    expect(state.fetch).not.toHaveBeenCalled()
  })
  it('propagates a rejected execution so the upload can be marked failed', async () => {
    state.fetch.mockResolvedValueOnce({ ok: false, status: 503 })
    await expect(publishIndexingJob(input)).rejects.toThrow('Could not start indexing job (503)')
  })
})
