import path from 'node:path'
import fs from 'node:fs/promises'
import { randomUUID } from 'node:crypto'
import { Storage } from '@google-cloud/storage'
import { generateShortId } from '../utils/id.js'
import { config } from '../config.js'
import type { StorageProvider, UploadFile } from './storage-provider.js'

let _gcsClient: Storage | null = null
function getGcsClient(): Storage {
  if (!_gcsClient) {
    _gcsClient = new Storage()
  }
  return _gcsClient
}

export class GcsStorageProvider implements StorageProvider {
  async save(namespace: string, fileName: string, file: UploadFile) {
    const ext = path.extname(fileName)
    const base = path.basename(fileName, ext)
    const storedName = `${base}_${generateShortId()}${ext}`
    const gcsKey = `${namespace}/${storedName}`

    // Upload to GCS
    const bucket = getGcsClient().bucket(config.gcsBucket)
    const blob = bucket.file(gcsKey)
    await blob.save(file.buffer, {
      contentType: file.mimeType,
      resumable: false,
      metadata: {
        metadata: {
          created_at: new Date().toISOString(),
          size: String(file.buffer.length),
          original_name: file.originalName,
        },
      },
    })

    // Also write to local disk so Python indexing can read it immediately
    const localDir = path.join(config.storageRoot, namespace)
    await fs.mkdir(localDir, { recursive: true })
    const absolutePath = path.join(localDir, storedName)
    await fs.writeFile(absolutePath, file.buffer)

    return {
      storageKey: gcsKey,
      absolutePath,
    }
  }
}

/**
 * Generate a signed URL for direct client-to-GCS upload (resumable).
 * Returns { gcsKey, storedName, signedUrl }.
 */
export async function generateSignedUploadUrl(
  namespace: string,
  fileName: string,
  mimeType: string,
): Promise<{ gcsKey: string; storedName: string; signedUrl: string }> {
  const ext = path.extname(fileName)
  const base = path.basename(fileName, ext)
  const storedName = `${base}_${generateShortId()}${ext}`
  const gcsKey = `${namespace}/${storedName}`

  const bucket = getGcsClient().bucket(config.gcsBucket)
  const blob = bucket.file(gcsKey)
  const [signedUrl] = await blob.getSignedUrl({
    version: 'v4',
    action: 'resumable',
    expires: Date.now() + 30 * 60 * 1000, // 30 minutes
    contentType: mimeType,
  })

  return { gcsKey, storedName, signedUrl }
}

/**
 * Download a GCS file to local disk so Python indexing can read it.
 * Returns the local absolute path.
 */
export async function downloadGcsFileToLocal(gcsKey: string, namespace: string): Promise<string> {
  const storedName = path.basename(gcsKey)
  const localDir = path.join(config.storageRoot, namespace)
  await fs.mkdir(localDir, { recursive: true })
  const absolutePath = path.join(localDir, storedName)
  const bucket = getGcsClient().bucket(config.gcsBucket)
  await bucket.file(gcsKey).download({ destination: absolutePath })
  return absolutePath
}

/**
 * Upload a local file to GCS under the given key. Used for server-side
 * generated artifacts (e.g. DALL-E images) that Python wrote to local disk.
 * Safe to skip via `config.storageProvider !== 'gcs'`.
 */
export async function uploadLocalFileToGcs(
  localPath: string,
  gcsKey: string,
  contentType?: string,
): Promise<void> {
  const bucket = getGcsClient().bucket(config.gcsBucket)
  await bucket.upload(localPath, {
    destination: gcsKey,
    resumable: false,
    ...(contentType ? { metadata: { contentType } } : {}),
  })
}

/**
 * Download a file from GCS to a local path. Returns the local path.
 */
export async function downloadFromGcs(gcsKey: string, localPath: string): Promise<string> {
  const dir = path.dirname(localPath)
  await fs.mkdir(dir, { recursive: true })
  const bucket = getGcsClient().bucket(config.gcsBucket)
  await bucket.file(gcsKey).download({ destination: localPath })
  return localPath
}

export async function restoreIndexingArtifacts(conversationId: string, localDir: string) {
  if (!process.env.INDEXING_RUN_JOB || config.storageProvider !== 'gcs') return
  await Promise.all(['_raw_text.json', '_page_summaries.json', '_chapters.json'].map(async (name) => {
    const localPath = path.join(localDir, name)
    try {
      await fs.access(localPath)
    } catch {
      const temporaryPath = `${localPath}.${randomUUID()}.tmp`
      try {
        await downloadFromGcs(`indexing-artifacts/${conversationId}/${name}`, temporaryPath)
        await fs.rename(temporaryPath, localPath)
      } catch (error) {
        await fs.rm(temporaryPath, { force: true })
        if ((error as { code?: number }).code !== 404) throw error
      }
    }
  }))
}

/**
 * Generate a short-lived signed URL for reading a GCS file (e.g. PDF preview).
 */
export async function generateSignedReadUrl(gcsKey: string, contentType?: string): Promise<string> {
  const bucket = getGcsClient().bucket(config.gcsBucket)
  const [url] = await bucket.file(gcsKey).getSignedUrl({
    version: 'v4',
    action: 'read',
    expires: Date.now() + 60 * 60 * 1000, // 1 hour
    ...(contentType ? { responseDisposition: 'inline', responseType: contentType } : {}),
  })
  return url
}

/**
 * Download all files for a conversation from GCS to a local directory.
 * Returns the list of local absolute paths.
 */
export async function downloadConversationFiles(
  conversationId: string,
  storageKeys: string[],
): Promise<string[]> {
  const localDir = path.join(config.storageRoot, conversationId)
  await fs.mkdir(localDir, { recursive: true })

  const localPaths: string[] = []
  for (const key of storageKeys) {
    const fileName = path.basename(key)
    const localPath = path.join(localDir, fileName)
    try {
      await fs.access(localPath)
      // Already downloaded
    } catch {
      await downloadFromGcs(key, localPath)
    }
    localPaths.push(localPath)
  }
  return localPaths
}
