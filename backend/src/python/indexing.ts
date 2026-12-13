import { config } from '../config.js'
import { beginBackendActivity } from '../lifecycle.js'
import * as Sentry from '@sentry/node'

function buildTracingHeaders(traceId?: string): Headers {
  const headers = new Headers({ 'Content-Type': 'application/json' })
  const traceData = Sentry.getTraceData()
  if (traceData['sentry-trace']) {
    headers.set('sentry-trace', traceData['sentry-trace'])
  }
  if (traceData.baggage) {
    headers.set('baggage', traceData.baggage)
  }
  if (traceId) {
    headers.set('x-trace-id', traceId)
  }
  return headers
}

export async function enrichMetadata(options: {
  filePaths: string[]
  exifMetadata?: Record<string, unknown>
  welcomeMessage?: string
}): Promise<Record<string, unknown>> {
  const response = await fetch(`${config.pythonServerUrl}/enrich-metadata`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      file_paths: options.filePaths,
      exif_metadata: options.exifMetadata || null,
      welcome_message: options.welcomeMessage || '',
    }),
  })

  if (!response.ok) {
    const text = await response.text()
    throw new Error(`Enrich-metadata error (${response.status}): ${text}`)
  }

  return response.json()
}

export async function indexConversation(options: {
  conversationId: string
  collectionName: string
  files: string[]
  traceId?: string
}) {
  const response = await fetch(`${config.pythonServerUrl}/index`, {
    method: 'POST',
    headers: buildTracingHeaders(options.traceId),
    body: JSON.stringify({
      conversation_id: options.conversationId,
      collection_name: options.collectionName,
      file_paths: options.files,
      trace_id: options.traceId || null,
    }),
  })

  if (!response.ok) {
    const text = await response.text()
    throw new Error(`Python server error (${response.status}): ${text}`)
  }

  const parsedJson = await response.json()
  return {
    stdout: JSON.stringify(parsedJson),
    stderr: '',
    parsedJson,
    stdoutLogPath: '',
    stderrLogPath: '',
  }
}

export type IndexStreamEvent = {
  event: 'welcome_message' | 'wiki_message' | 'c4_message' | 'page_progress' | 'complete' | 'error'
  data: Record<string, unknown>
}

/**
 * Streaming variant of indexConversation that yields NDJSON events
 * as the Python server processes the document:
 *   welcome_message → welcome text is ready
 *   complete        → indexing finished (chunks upserted, questions generated)
 */
export async function* indexConversationStream(options: {
  conversationId: string
  collectionName: string
  files: string[]
  traceId?: string
  userLanguage?: string
}): AsyncGenerator<IndexStreamEvent> {
  const finish = await beginBackendActivity()
  if (!finish) throw new Error('Backend services are changing state. Please retry indexing.')
  try {
    yield* streamIndexing(options)
  } finally {
    await finish().catch((error) => console.warn('[lifecycle] Could not release indexing lease', error))
  }
}

async function* streamIndexing(options: {
  conversationId: string
  collectionName: string
  files: string[]
  traceId?: string
  userLanguage?: string
}): AsyncGenerator<IndexStreamEvent> {
  const response = await fetch(`${config.pythonServerUrl}/index-stream`, {
    method: 'POST',
    headers: buildTracingHeaders(options.traceId),
    body: JSON.stringify({
      conversation_id: options.conversationId,
      collection_name: options.collectionName,
      file_paths: options.files,
      trace_id: options.traceId || null,
      user_language: options.userLanguage || null,
    }),
  })

  if (!response.ok) {
    const text = await response.text()
    throw new Error(`Python server error (${response.status}): ${text}`)
  }

  if (!response.body) {
    throw new Error('No response body from Python server')
  }

  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  let receivedTerminalEvent = false

  function parseEvent(line: string): IndexStreamEvent | undefined {
    if (!line.trim()) return undefined
    try {
      const event = JSON.parse(line) as IndexStreamEvent
      if (event.event === 'complete' || event.event === 'error') receivedTerminalEvent = true
      return event
    } catch {
      return undefined
    }
  }

  while (true) {
    const { done, value } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true })

    const lines = buffer.split('\n')
    buffer = lines.pop()! // keep incomplete line in buffer

    for (const line of lines) {
      const event = parseEvent(line)
      if (event) yield event
    }
  }

  const finalEvent = parseEvent(buffer + decoder.decode())
  if (finalEvent) yield finalEvent

  if (!receivedTerminalEvent) {
    throw new Error('Document indexing was interrupted before completion')
  }
}

export async function describeUrl(options: {
  url: string
  conversationId: string
  collectionName: string
  traceId?: string
}) {
  const response = await fetch(`${config.pythonServerUrl}/describe-url`, {
    method: 'POST',
    headers: buildTracingHeaders(options.traceId),
    body: JSON.stringify({
      url: options.url,
      conversation_id: options.conversationId,
      collection_name: options.collectionName,
      trace_id: options.traceId || null,
    }),
  })

  if (!response.ok) {
    const text = await response.text()
    throw new Error(`Python server error (${response.status}): ${text}`)
  }

  const parsedJson = await response.json()
  return {
    stdout: JSON.stringify(parsedJson),
    stderr: '',
    parsedJson,
    stdoutLogPath: '',
    stderrLogPath: '',
  }
}
