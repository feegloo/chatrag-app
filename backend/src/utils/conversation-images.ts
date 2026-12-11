/** Pick only conversation-owned images, never arbitrary URLs from message text. */
import path from 'node:path'
import fs from 'node:fs/promises'
import { randomUUID } from 'node:crypto'
import type { ConversationMessageRecord, UploadedFileRecord } from '../types.js'

export const MAX_CONVERSATION_IMAGES = 3
const IMAGE_EXTENSIONS = new Set(['.png', '.jpg', '.jpeg', '.webp', '.gif'])

type ImageCandidate = { storageKey: string; createdAt: number; order: number }

function timestamp(value: unknown): number {
  const parsed = value instanceof Date ? value.getTime() : Date.parse(String(value || ''))
  return Number.isFinite(parsed) ? parsed : 0
}

export function pickConversationImages(options: {
  conversationId: string
  storageNamespace: string
  messages: ConversationMessageRecord[]
  files: UploadedFileRecord[]
}): string[] {
  const { conversationId, storageNamespace, messages, files } = options
  const candidates: ImageCandidate[] = []
  for (const file of files) {
    if (IMAGE_EXTENSIONS.has(path.extname(file.original_name).toLowerCase())) {
      candidates.push({
        storageKey: file.storage_key,
        createdAt: timestamp(file.created_at),
        order: candidates.length,
      })
    }
  }
  for (const message of messages) {
    if (message.role !== 'assistant') continue
    for (const match of message.content.matchAll(/!\[[^\]]*\]\(([^\s)]+)\)/g)) {
      try {
        const url = new URL(match[1], 'https://chatrag.app')
        if (!['chatrag.app', 'www.chatrag.app'].includes(url.hostname)) continue
        const parts = url.pathname.split('/')
        if (parts.length !== 5 || parts[1] !== 'api' || parts[2] !== 'storage') continue
        const fileName = decodeURIComponent(parts[4])
        if (
          fileName !== path.basename(fileName) ||
          fileName.includes('\\') ||
          fileName.includes('\0')
        )
          continue
        if (!IMAGE_EXTENSIONS.has(path.extname(fileName).toLowerCase())) continue
        let storageKey = `${storageNamespace}/${fileName}`
        if (parts[3] !== conversationId && parts[3] !== storageNamespace) {
          const reused = message.citations_json?._reusedImage
          if (
            reused?.sourceConversationId !== parts[3] ||
            !/^[a-f0-9-]{36}$/i.test(reused?.sourceImageId || '')
          )
            continue
          storageKey = `reused:${reused.sourceImageId}:${parts[3]}/${fileName}`
        }
        candidates.push({
          storageKey,
          createdAt: timestamp(message.created_at),
          order: candidates.length,
        })
      } catch {
        /* malformed or unrelated links are not image inputs */
      }
    }
  }
  candidates.sort((a, b) => a.createdAt - b.createdAt || a.order - b.order)
  const unique = new Map<string, ImageCandidate>()
  for (const candidate of candidates) {
    unique.delete(candidate.storageKey)
    unique.set(candidate.storageKey, candidate)
  }
  return [...unique.keys()].slice(-MAX_CONVERSATION_IMAGES)
}

export async function resolveConversationImagePaths(options: {
  storageKeys: string[]
  storageRoot: string
  storageNamespace: string
  hydrateFromGcs?: (key: string, localPath: string) => Promise<unknown>
  resolveReusedImage?: (
    id: string,
  ) => Promise<{ conversation_id: string; storage_namespace: string; file_name: string } | null>
  onError?: (error: unknown) => void
}): Promise<string[]> {
  const directory = path.resolve(options.storageRoot, options.storageNamespace)
  const paths = await Promise.all(
    options.storageKeys.slice(-MAX_CONVERSATION_IMAGES).map(async (key) => {
      const reused = /^reused:([a-f0-9-]{36}):([A-Za-z0-9_-]+)\/([^/]+)$/i.exec(key)
      const localPath = reused
        ? path.join(directory, `context-ref-${reused[1]}-${reused[3]}`)
        : path.resolve(options.storageRoot, key)
      if (path.dirname(localPath) !== directory) return null
      try {
        try {
          await fs.access(localPath)
        } catch {
          if (!options.hydrateFromGcs) return null
          let sourceKey = key
          if (reused) {
            const record = await options.resolveReusedImage?.(reused[1])
            if (
              !record ||
              record.conversation_id !== reused[2] ||
              record.file_name !== reused[3] ||
              !/^[A-Za-z0-9_-]+$/.test(record.storage_namespace)
            )
              return null
            sourceKey = `${record.storage_namespace}/${record.file_name}`
          }
          const temporary = `${localPath}.${randomUUID()}.tmp`
          try {
            await options.hydrateFromGcs(sourceKey, temporary)
            await fs.rename(temporary, localPath)
          } finally {
            await fs.rm(temporary, { force: true })
          }
        }
        return localPath
      } catch (error) {
        options.onError?.(error)
        return null
      }
    }),
  )
  return paths.filter((p): p is string => p !== null)
}
