/** Dispatch GCS manifests to the indexing job and relay persisted progress events. */

import { Storage } from '@google-cloud/storage'
import { config } from './config.js'
import { query } from './db.js'

export type PublishIndexingJobInput = {
  conversationId: string
  collectionName: string
  /**
   * Each entry is either:
   *   - a local absolute path (single-machine dev), or
   *   - a ``gs://bucket/key`` URI, or
   *   - a ``<local>|gs://...`` pair so the worker tries the local file
   *     first and falls back to GCS download.
   */
  filePaths: string[]
  storageNamespace?: string | null
  metadata?: Record<string, unknown>
}

export async function publishIndexingJob(
  input: PublishIndexingJobInput,
): Promise<string> {
  if (input.filePaths.length === 0) {
    throw new Error('publishIndexingJob: filePaths must not be empty')
  }
  const runJob = process.env.INDEXING_RUN_JOB
  if (!runJob) throw new Error('INDEXING_RUN_JOB is required for cloud_run indexing')
  const payload = {
    workerName: 'chatrag-backend',
    fileName: input.filePaths,
    conversationId: input.conversationId,
    collectionName: input.collectionName,
    jobId: cryptoRandomId(),
    storageNamespace: input.storageNamespace ?? null,
    metadata: input.metadata ?? {},
  }
  const data = Buffer.from(JSON.stringify(payload), 'utf8')
  const storage = new Storage()
  const objectName = `indexing-manifests/${payload.jobId}.json`
  await storage.bucket(config.gcsBucket).file(objectName).save(data, {
    resumable: false,
    contentType: 'application/json',
    preconditionOpts: { ifGenerationMatch: 0 },
  })
  const token = await storage.authClient.getAccessToken()
  if (!token) throw new Error('No credentials for Cloud Run indexing')
  const response = await fetch(`https://run.googleapis.com/v2/${runJob}:run`, {
    method: 'POST',
    headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
    body: JSON.stringify({
      overrides: {
        containerOverrides: [{
          env: [{ name: 'INDEX_JOB_MANIFEST', value: objectName }],
        }],
      },
    }),
    signal: AbortSignal.timeout(15_000),
  })
  if (!response.ok) throw new Error(`Could not start indexing job (${response.status})`)
  return payload.jobId
}

/**
 * Atomically claim one event row, returning null if another backend
 * replica already processed it. The ``processed_at`` flip is the
 * exactly-once guarantee for handlers that have side-effects (welcome
 * message insert, status update, SSE emit).
 */
export async function claimIndexingEvent(
  eventId: number,
): Promise<{
  id: number
  conversation_id: string
  event_type: string
  payload: Record<string, unknown>
} | null> {
  const result = await query(
    `UPDATE indexing_events
        SET processed_at = NOW()
      WHERE id = $1 AND processed_at IS NULL
      RETURNING id, conversation_id, event_type, payload`,
    [eventId],
  )
  if (result.rows.length === 0) return null
  const row = result.rows[0]
  return {
    id: Number(row.id),
    conversation_id: row.conversation_id,
    event_type: row.event_type,
    payload: row.payload ?? {},
  }
}

/**
 * Replay events after a given id for a conversation. Used by browsers
 * that reconnect mid-indexing and need to catch up on progress emitted
 * while disconnected. ``sinceId`` of 0 returns every event ever persisted.
 */
export async function getEventsSince(
  conversationId: string,
  sinceId: number,
  limit = 500,
): Promise<
  Array<{
    id: number
    event_type: string
    payload: Record<string, unknown>
  }>
> {
  const result = await query(
    `SELECT id, event_type, payload
       FROM indexing_events
      WHERE conversation_id = $1 AND id > $2
   ORDER BY id ASC
      LIMIT $3`,
    [conversationId, sinceId, limit],
  )
  return result.rows.map((row) => ({
    id: Number(row.id),
    event_type: row.event_type,
    payload: row.payload ?? {},
  }))
}

function cryptoRandomId(): string {
  // Cheap UUIDv4 without pulling another dep — only used as a correlation
  // id surfaced in Sentry/logs; not security-sensitive.
  const bytes = new Uint8Array(16)
  for (let i = 0; i < 16; i++) bytes[i] = Math.floor(Math.random() * 256)
  bytes[6] = (bytes[6] & 0x0f) | 0x40
  bytes[8] = (bytes[8] & 0x3f) | 0x80
  const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('')
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`
}
