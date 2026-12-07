import { createHash, randomUUID, timingSafeEqual } from 'node:crypto'
import { Storage } from '@google-cloud/storage'
import type { Context, Next } from 'koa'
import { query } from './db.js'

const idleMs = 30 * 60 * 1000
const transitionMs = 60 * 1000
const leaseMs = 31 * 60 * 1000
const bucket = process.env.LIFECYCLE_BUCKET
const sqlInstance = process.env.LIFECYCLE_SQL_INSTANCE
const idleToken = process.env.LIFECYCLE_IDLE_TOKEN
const statePath = 'lifecycle/activity.json'
const controller = process.env.LIFECYCLE_CONTROLLER === 'true'
const enabled = Boolean(bucket && (!controller || (sqlInstance && idleToken)))
const storage = new Storage()
const indexingJob = process.env.INDEXING_RUN_JOB

type Activity = {
  lastActiveAt: number
  stopLock: string | null
  stopLockUntil: number
  leases: Record<string, number>
}

function isStatus(error: unknown, status: number) {
  return (error as { code?: number })?.code === status
}

async function updateActivity<T>(change: (state: Activity, now: number) => T): Promise<T> {
  const file = storage.bucket(bucket!).file(statePath)
  for (let attempt = 0; attempt < 8; attempt++) {
    let generation = '0'
    const now = Date.now()
    let state: Activity = { lastActiveAt: now, stopLock: null, stopLockUntil: 0, leases: {} }
    try {
      const [metadata] = await file.getMetadata()
      generation = String(metadata.generation)
      const [body] = await storage.bucket(bucket!).file(statePath, { generation }).download()
      state = JSON.parse(body.toString('utf8')) as Activity
    } catch (error) {
      if (!isStatus(error, 404)) throw error
      if (generation !== '0') continue
    }

    for (const [id, expires] of Object.entries(state.leases)) {
      if (expires <= now) delete state.leases[id]
    }
    const result = change(state, now)
    try {
      await file.save(JSON.stringify(state), {
        resumable: false,
        contentType: 'application/json',
        preconditionOpts: { ifGenerationMatch: generation },
      })
      return result
    } catch (error) {
      if (!isStatus(error, 412)) throw error
    }
  }
  throw new Error('Could not update backend activity after concurrent changes')
}

async function sqlRequest(method: 'GET' | 'PATCH', activationPolicy?: 'ALWAYS' | 'NEVER') {
  const project = await storage.authClient.getProjectId()
  const url = `https://sqladmin.googleapis.com/sql/v1beta4/projects/${encodeURIComponent(project)}/instances/${encodeURIComponent(sqlInstance!)}`
  const token = await storage.authClient.getAccessToken()
  if (!token) throw new Error('Lifecycle service account is unavailable')
  const headers = new Headers({ Authorization: `Bearer ${token}` })
  if (activationPolicy) headers.set('Content-Type', 'application/json')
  return fetch(url, {
    method,
    headers,
    body: activationPolicy ? JSON.stringify({ settings: { activationPolicy } }) : undefined,
    signal: AbortSignal.timeout(10_000),
  })
}

async function wakeDatabase() {
  const stopped = await updateActivity((state, now) => {
    state.lastActiveAt = now
    return state.stopLockUntil > now
  })
  if (stopped) return false

  const response = await sqlRequest('GET')
  if (!response.ok) throw new Error(`Cloud SQL status request failed (${response.status})`)
  const state = (await response.json()) as {
    state?: string
    settings?: { activationPolicy?: string }
  }
  if (state.settings?.activationPolicy === 'NEVER') {
    const start = await sqlRequest('PATCH', 'ALWAYS')
    if (!start.ok && start.status !== 409) {
      throw new Error(`Cloud SQL start request failed (${start.status})`)
    }
    return false
  }
  if (state.state !== 'RUNNABLE') return false
  const readyUrl = process.env.LIFECYCLE_BACKEND_READY_URL
  if (!readyUrl) throw new Error('Backend readiness endpoint is not configured')
  const ready = await fetch(readyUrl, { signal: AbortSignal.timeout(15_000) })
  return ready.ok
}

async function stopIdleDatabase() {
  const lock = randomUUID()
  const idle = await updateActivity((state, now) => {
    if (
      state.stopLockUntil > now ||
      now - state.lastActiveAt < idleMs ||
      Object.keys(state.leases).length > 0
    ) return false
    state.stopLock = lock
    state.stopLockUntil = now + transitionMs
    return true
  })
  if (!idle) return false
  try {
    if (await indexingJobIsActive()) return false
    const response = await sqlRequest('GET')
    if (!response.ok) throw new Error(`Cloud SQL status request failed (${response.status})`)
    const state = (await response.json()) as { settings?: { activationPolicy?: string } }
    if (state.settings?.activationPolicy === 'NEVER') return true
    const stop = await sqlRequest('PATCH', 'NEVER')
    if (!stop.ok && stop.status !== 409) throw new Error(`Cloud SQL stop failed (${stop.status})`)
    return stop.ok
  } finally {
    await updateActivity((state) => {
      if (state.stopLock === lock) {
        state.stopLock = null
        state.stopLockUntil = 0
      }
    })
  }
}

async function indexingJobIsActive() {
  if (!indexingJob) return false
  const token = await storage.authClient.getAccessToken()
  if (!token) throw new Error('Lifecycle service account is unavailable')
  const url = new URL(`https://run.googleapis.com/v2/${indexingJob}/executions`)
  url.searchParams.set('pageSize', '100')
  let pageToken: string | undefined
  do {
    if (pageToken) url.searchParams.set('pageToken', pageToken)
    const response = await fetch(url, {
      headers: { Authorization: `Bearer ${token}` },
      signal: AbortSignal.timeout(10_000),
    })
    if (!response.ok) throw new Error(`Could not check active indexing (${response.status})`)
    const data = (await response.json()) as {
      executions?: Array<{ completionTime?: string }>
      nextPageToken?: string
    }
    if (data.executions?.some((execution) => {
      if (!execution.completionTime) return true
      return Date.now() - Date.parse(execution.completionTime) < idleMs
    })) return true
    pageToken = data.nextPageToken
  } while (pageToken)
  return false
}

function hasIdleToken(header: string) {
  const digest = (value: string) => createHash('sha256').update(value).digest()
  return timingSafeEqual(digest(header), digest(`Bearer ${idleToken}`))
}

export async function beginBackendActivity() {
  if (!enabled) return async () => {}
  const id = randomUUID()
  const acquired = await updateActivity((state, now) => {
    if (state.stopLockUntil > now) return false
    state.lastActiveAt = now
    state.leases[id] = now + leaseMs
    return true
  })
  if (!acquired) return null
  return async () => {
    await updateActivity((state, now) => {
      delete state.leases[id]
      state.lastActiveAt = now
    })
  }
}

export async function lifecycleMiddleware(ctx: Context, next: Next) {
  if (!enabled) return next()
  if (controller && ctx.method === 'POST' && ctx.path === '/api/lifecycle/wake') {
    const ready = await wakeDatabase()
    ctx.status = ready ? 200 : 202
    ctx.set('Cache-Control', 'no-store')
    ctx.body = { ready }
    return
  }
  if (controller && ctx.method === 'POST' && ctx.path === '/api/lifecycle/idle') {
    if (!hasIdleToken(ctx.get('authorization'))) {
      ctx.status = 401
      return
    }
    ctx.body = { stopped: await stopIdleDatabase() }
    return
  }
  if (controller) return next()
  if (ctx.method === 'GET' && ctx.path === '/api/lifecycle/ready') {
    try {
      await query('SELECT 1')
      ctx.body = { ready: true }
    } catch {
      ctx.status = 503
      ctx.body = { ready: false }
    }
    return
  }
  if (
    !ctx.path.startsWith('/api/') ||
    ctx.method === 'OPTIONS' ||
    ctx.path === '/api/health' ||
    ctx.path === '/api/events' ||
    ctx.path.endsWith('/events')
  ) return next()

  const finish = await beginBackendActivity()
  if (!finish) {
    ctx.status = 503
    ctx.body = { error: 'Backend services are changing state. Please retry.' }
    return
  }
  try {
    await next()
  } finally {
    await finish().catch((error) => console.warn('[lifecycle] Could not release request lease', error))
  }
}
