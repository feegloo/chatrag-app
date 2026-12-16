import Koa from 'koa'
import request from 'supertest'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const state = vi.hoisted(() => ({
  mode: 'cloud_run', role: 'owner', localPath: undefined as string | undefined,
  publish: vi.fn(async () => 'job-id'),
  index: vi.fn(async () => ({ parsedJson: {} })),
  status: vi.fn(async () => {}),
}))
vi.mock('../src/config.js', () => ({ config: {
  get workerMode() { return state.mode }, storageProvider: 'gcs', gcsBucket: 'offline-bucket',
} }))
vi.mock('../src/repositories/conversations.js', async (original) => ({
  ...(await original() as object),
  resolveConversationRole: async () => state.role,
  getConversation: async () => ({
    conversation: { storage_namespace: 'namespace', vector_collection_name: 'collection' }, files: [],
  }),
  insertUploadedFile: async () => {},
  updateConversationStatus: state.status,
}))
vi.mock('../src/storage/index.js', () => ({ createStorageProvider: () => ({
  save: async () => ({ storageKey: 'namespace/stored.txt', absolutePath: state.localPath }),
}) }))
vi.mock('../src/indexing-jobs.js', () => ({ publishIndexingJob: state.publish }))
vi.mock('../src/python/indexing.js', () => ({ indexConversation: state.index, describeUrl: vi.fn() }))
import { conversationsRouter } from '../src/routes/conversations.js'
const app = new Koa().use(conversationsRouter.routes()).callback()
const upload = () => request(app).post('/conversations/test123456789012/files')
  .attach('files', Buffer.from('Offline indexing control'), 'control.txt')

beforeEach(() => {
  state.mode = 'cloud_run'
  state.role = 'owner'
  state.localPath = undefined
  state.publish.mockReset().mockResolvedValue('job-id')
  state.index.mockClear()
  state.status.mockClear()
})
describe('adding files to the lean API', () => {
  it('dispatches GCS files to the index job without requiring a local copy', async () => {
    expect((await upload()).status).toBe(200)
    expect(state.publish).toHaveBeenCalledWith(expect.objectContaining({
      filePaths: ['gs://offline-bucket/namespace/stored.txt'],
      storageNamespace: 'namespace', collectionName: 'collection',
      metadata: { uploadedFileNames: ['control.txt'], storedToOriginal: { 'stored.txt': 'control.txt' } },
    }))
    expect(state.index).not.toHaveBeenCalled()
  })
  it('preserves local inline mode', async () => {
    state.mode = 'inline'
    state.localPath = '/tmp/stored.txt'
    expect((await upload()).status).toBe(200)
    expect(state.index).toHaveBeenCalledWith(expect.objectContaining({ files: ['/tmp/stored.txt'] }))
    expect(state.publish).not.toHaveBeenCalled()
  })
  it('marks a rejected dispatch as failed instead of leaving Processing indefinitely', async () => {
    state.publish.mockRejectedValueOnce(new Error('Offline dispatch failure'))
    expect((await upload()).status).toBe(500)
    expect(state.status).toHaveBeenCalledWith('test123456789012', 'failed', 'Could not start indexing')
  })
  it('does not dispatch files for a viewer', async () => {
    state.role = 'viewer'
    expect((await upload()).status).toBe(403)
    expect(state.publish).not.toHaveBeenCalled()
  })
})
