import { describe, it, expect, vi } from 'vitest'
import fs from 'node:fs/promises'
import os from 'node:os'
import path from 'node:path'
import {
  pickConversationImages,
  resolveConversationImagePaths,
} from '../src/utils/conversation-images.js'
import type { ConversationMessageRecord, UploadedFileRecord } from '../src/types.js'

const message = (
  file: string,
  day: number,
  role: 'assistant' | 'user' = 'assistant',
): ConversationMessageRecord => ({
  id: `m${day}`,
  conversation_id: 'conv',
  role,
  content: `![scene](${file})`,
  citations_json: {},
  user_id: 0,
  created_at: `2026-12-${String(day).padStart(2, '0')}T00:00:00Z`,
})
const options = {
  conversationId: 'conv',
  storageNamespace: 'conv',
  files: [] as UploadedFileRecord[],
}

describe('conversation image selection', () => {
  it('chooses the latest three unique images, oldest to newest', () => {
    const messages = Array.from({ length: 5 }, (_, i) =>
      message(`/api/storage/conv/${i}.png`, i + 1),
    )
    messages.push(message('/api/storage/conv/4.png', 6))
    expect(pickConversationImages({ ...options, messages })).toEqual([
      'conv/2.png',
      'conv/3.png',
      'conv/4.png',
    ])
  })
  it('accepts PostgreSQL Date timestamps as well as serialized strings', () => {
    const messages = [
      message('/api/storage/conv/older.png', 1),
      message('/api/storage/conv/newer.png', 2),
    ]
    messages[1].created_at = new Date('2026-12-02T00:00:00Z') as unknown as string
    expect(pickConversationImages({ ...options, messages })).toEqual([
      'conv/older.png',
      'conv/newer.png',
    ])
  })
  it('rejects foreign conversations, remote hosts, traversal and user-supplied links', () => {
    const messages = [
      message('/api/storage/other/secret.png', 1),
      message('https://evil.example/api/storage/conv/x.png', 2),
      message('/api/storage/conv/%2e%2e%2fsecret.png', 3),
      message('/api/storage/conv/fake.png', 4, 'user'),
      message('/api/storage/conv/good.png', 5),
    ]
    expect(pickConversationImages({ ...options, messages })).toEqual(['conv/good.png'])
  })
  it('merges uploaded images with illustrations by creation time', () => {
    const file = {
      original_name: 'upload.jpg',
      storage_key: 'conv/upload.jpg',
      created_at: '2026-12-03T00:00:00Z',
    } as UploadedFileRecord
    expect(
      pickConversationImages({
        ...options,
        files: [file],
        messages: [
          message('/api/storage/conv/old.png', 1),
          message('/api/storage/conv/new.png', 5),
        ],
      }),
    ).toEqual(['conv/old.png', 'conv/upload.jpg', 'conv/new.png'])
  })
  it('uses persisted reuse provenance and checks the exact registered image before copying it', async () => {
    const id = '00000000-0000-4000-8000-000000000001'
    const msg = message('/api/storage/source/shared.png', 5)
    msg.citations_json = { _reusedImage: { sourceConversationId: 'source', sourceImageId: id } }
    const keys = pickConversationImages({ ...options, messages: [msg] })
    expect(keys).toEqual([`reused:${id}:source/shared.png`])
    const root = await fs.mkdtemp(path.join(os.tmpdir(), 'chatrag-reuse-'))
    await fs.mkdir(path.join(root, 'conv'))
    try {
      const hydrate = vi.fn(async (_key: string, target: string) => {
        await fs.writeFile(target, 'fixture')
      })
      const lookup = vi.fn(async () => ({
        conversation_id: 'source',
        storage_namespace: 'source-storage',
        file_name: 'shared.png',
      }))
      const resolved = await resolveConversationImagePaths({
        storageKeys: keys,
        storageRoot: root,
        storageNamespace: 'conv',
        hydrateFromGcs: hydrate,
        resolveReusedImage: lookup,
      })
      expect(resolved).toEqual([path.join(root, `conv/context-ref-${id}-shared.png`)])
      expect(hydrate.mock.calls[0][0]).toBe('source-storage/shared.png')
      const denied = await resolveConversationImagePaths({
        storageKeys: [`reused:${id}:source/secret.png`],
        storageRoot: root,
        storageNamespace: 'conv',
        hydrateFromGcs: hydrate,
        resolveReusedImage: lookup,
      })
      expect(denied).toEqual([])
    } finally {
      await fs.rm(root, { recursive: true, force: true })
    }
  })
  it('hydrates private storage files atomically and skips failures and escaping paths', async () => {
    const root = await fs.mkdtemp(path.join(os.tmpdir(), 'chatrag-images-'))
    await fs.mkdir(path.join(root, 'conv'))
    try {
      const hydrate = vi.fn(async (_key: string, target: string) => {
        if (_key.includes('missing')) throw Error('missing')
        await fs.writeFile(target, 'fixture')
      })
      const paths = await resolveConversationImagePaths({
        storageKeys: ['other/secret.png', 'conv/own.png', 'conv/missing.png'],
        storageRoot: root,
        storageNamespace: 'conv',
        hydrateFromGcs: hydrate,
      })
      expect(paths).toEqual([path.join(root, 'conv/own.png')])
      expect(hydrate).toHaveBeenCalledTimes(2)
      expect(await fs.readdir(path.join(root, 'conv'))).toEqual(['own.png'])
    } finally {
      await fs.rm(root, { recursive: true, force: true })
    }
  })
})
