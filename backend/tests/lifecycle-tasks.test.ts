import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const data = vi.hoisted(() => ({
  storageCalls: 0,
  state: { lastActiveAt: 0, stopLock: null as string | null, stopLockUntil: 0, leases: {} },
}))
vi.mock('../src/db.js', () => ({ query: vi.fn() }))
vi.mock('@google-cloud/storage', () => ({ Storage: class {
  authClient = {
    getAccessToken: async () => 'test-google-token',
    getProjectId: async () => 'test-project',
  }
  bucket() {
    data.storageCalls++
    return { file: () => ({
      getMetadata: async () => [{ generation: '1' }],
      download: async () => [Buffer.from(JSON.stringify(data.state))],
      save: async (body: string) => { data.state = JSON.parse(body) },
    }) }
  }
} }))

function context(path: string, token = 'Bearer test-idle-token') {
  return { method: 'POST', path, get: () => token, set: vi.fn(), status: 0, body: {} }
}

beforeEach(() => {
  vi.resetModules()
  vi.useFakeTimers()
  vi.setSystemTime(new Date('2026-12-08T12:06:00Z'))
  vi.stubEnv('LIFECYCLE_BUCKET', 'test-bucket')
  vi.stubEnv('LIFECYCLE_CONTROLLER', 'true')
  vi.stubEnv('LIFECYCLE_SQL_INSTANCE', 'test-sql')
  vi.stubEnv('LIFECYCLE_IDLE_TOKEN', 'test-idle-token')
  vi.stubEnv('LIFECYCLE_BACKEND_READY_URL', 'https://backend.test/ready')
  vi.stubEnv('LIFECYCLE_TASKS_QUEUE', 'projects/test-project/locations/europe-west1/queues/idle')
  vi.stubEnv('LIFECYCLE_TASKS_TARGET', 'https://controller.test/api/lifecycle/idle')
  vi.stubEnv('INDEXING_RUN_JOB', '')
  data.storageCalls = 0
  data.state = { lastActiveAt: Date.now(), stopLock: null, stopLockUntil: 0, leases: {} }
})
afterEach(() => {
  vi.unstubAllEnvs()
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

describe('event-driven database lifecycle', () => {
  it('rejects retired wake requests without any activity, task or SQL side effects', async () => {
    const request = vi.fn()
    vi.stubGlobal('fetch', request)
    for (const controller of ['true', 'false']) {
      vi.stubEnv('LIFECYCLE_CONTROLLER', controller)
      vi.resetModules()
      const { lifecycleMiddleware } = await import('../src/lifecycle.js')
      for (const method of ['GET', 'POST']) {
        const ctx = { ...context('/api/lifecycle/wake'), method }
        const next = vi.fn()
        await lifecycleMiddleware(ctx as never, next)
        expect(ctx.status).toBe(410)
        expect(next).not.toHaveBeenCalled()
      }
    }
    expect(data.storageCalls).toBe(0)
    expect(request).not.toHaveBeenCalled()
  })

  it('accepts only POST on the new wake path', async () => {
    const request = vi.fn()
    vi.stubGlobal('fetch', request)
    const { lifecycleMiddleware } = await import('../src/lifecycle.js')
    const ctx = { ...context('/api/wake'), method: 'GET' }
    await lifecycleMiddleware(ctx as never, vi.fn())
    expect(ctx.status).toBe(405)
    expect(data.storageCalls).toBe(0)
    expect(request).not.toHaveBeenCalled()
  })

  it('starts a stopped database only through the new wake path', async () => {
    const request = vi.fn(async (url: string, init?: RequestInit) => {
      if (url.includes('cloudtasks')) return Response.json({})
      if (init?.method === 'PATCH') return Response.json({status:'PENDING'})
      return Response.json({state:'RUNNABLE',settings:{activationPolicy:'NEVER'}})
    })
    vi.stubGlobal('fetch', request)
    const { lifecycleMiddleware } = await import('../src/lifecycle.js')
    const ctx = context('/api/wake')
    await lifecycleMiddleware(ctx as never, vi.fn())
    expect(ctx.status).toBe(202)
    expect(ctx.body).toEqual({ready:false})
    const patch = request.mock.calls.find(([,init])=>init?.method==='PATCH')
    expect(JSON.parse(patch?.[1]?.body as string)).toEqual({settings:{activationPolicy:'ALWAYS'}})
  })

  it('does not contact Cloud Storage for ordinary API requests', async () => {
    vi.stubEnv('LIFECYCLE_CONTROLLER', 'false')
    const request = vi.fn()
    vi.stubGlobal('fetch', request)
    const { lifecycleMiddleware } = await import('../src/lifecycle.js')
    const next = vi.fn(async () => {})
    for (const [method, path] of [['GET', '/api/conversations/example'], ['POST', '/api/conversations/batch'], ['POST', '/api/ask']]) {
      const ctx = { ...context(path), method }
      await lifecycleMiddleware(ctx as never, next)
    }
    expect(next).toHaveBeenCalledTimes(3)
    expect(data.storageCalls).toBe(0)
    expect(request).not.toHaveBeenCalled()
  })

  it('does not acknowledge wake while a stop lock is active', async () => {
    data.state.stopLockUntil = Date.now() + 60_000
    const request = vi.fn(async () => Response.json({}))
    vi.stubGlobal('fetch', request)
    const { lifecycleMiddleware } = await import('../src/lifecycle.js')
    const ctx = context('/api/wake')
    await lifecycleMiddleware(ctx as never, vi.fn())
    expect(ctx.status).toBe(503)
    expect(ctx.body).toEqual({ready:false})
    expect(ctx.set).toHaveBeenCalledWith('Retry-After', '5')
    expect(request.mock.calls.every(([url]) => String(url).includes('cloudtasks'))).toBe(true)
  })

  it('retries a wake rejected by a concurrent SQL stop rather than acknowledging it', async () => {
    let conflict = true
    const request = vi.fn(async (url: string, init?: RequestInit) => {
      if (url.includes('cloudtasks')) return Response.json({})
      if (init?.method === 'PATCH') return Response.json({}, {status: conflict ? 409 : 200})
      return Response.json({state:'RUNNABLE',settings:{activationPolicy:'NEVER'}})
    })
    vi.stubGlobal('fetch', request)
    const { lifecycleMiddleware } = await import('../src/lifecycle.js')
    const blocked = context('/api/wake')
    await lifecycleMiddleware(blocked as never, vi.fn())
    expect(blocked.status).toBe(503)
    conflict = false
    const accepted = context('/api/wake')
    await lifecycleMiddleware(accepted as never, vi.fn())
    expect(accepted.status).toBe(202)
    expect(request.mock.calls.filter(([,init]) => init?.method === 'PATCH')).toHaveLength(2)
  })

  it('schedules one delayed check across repeated readiness polls', async () => {
    const request = vi.fn(async (url: string) => {
      if (url.includes('cloudtasks')) return new Response('{}')
      if (url.includes('sqladmin')) return Response.json({state:'RUNNABLE',settings:{activationPolicy:'ALWAYS'}})
      return Response.json({ready:true})
    })
    vi.stubGlobal('fetch', request)
    const { lifecycleMiddleware } = await import('../src/lifecycle.js')
    for (let count = 0; count < 2; count++) {
      const ctx = context('/api/wake')
      await lifecycleMiddleware(ctx as never, vi.fn())
      expect(ctx.body).toEqual({ready:true})
    }
    const tasks = request.mock.calls.filter(([url]) => url.includes('cloudtasks'))
    expect(tasks).toHaveLength(1)
    const task = JSON.parse((tasks[0] as unknown as [string, RequestInit])[1].body as string).task
    expect(task.scheduleTime).toBe('2026-12-08T12:30:00.000Z')
  })

  it('reschedules after actual user activity without stopping SQL', async () => {
    data.state.lastActiveAt = Date.now() - 10 * 60_000
    const request = vi.fn(async () => new Response('{}'))
    vi.stubGlobal('fetch', request)
    const { lifecycleMiddleware } = await import('../src/lifecycle.js')
    const ctx = context('/api/lifecycle/idle')
    await lifecycleMiddleware(ctx as never, vi.fn())
    expect(ctx.body).toEqual({stopped:false})
    expect(request).toHaveBeenCalledTimes(1)
    const task = JSON.parse(request.mock.calls[0][1].body as string).task
    expect(task.scheduleTime).toBe('2026-12-08T12:26:00.000Z')
    expect(data.state.lastActiveAt).toBe(Date.now() - 10 * 60_000)
  })

  it('ends the chain once SQL is stopped', async () => {
    data.state.lastActiveAt = Date.now() - 35 * 60_000
    const request = vi.fn(async () => Response.json({settings:{activationPolicy:'NEVER'}}))
    vi.stubGlobal('fetch', request)
    const { lifecycleMiddleware } = await import('../src/lifecycle.js')
    const ctx = context('/api/lifecycle/idle')
    await lifecycleMiddleware(ctx as never, vi.fn())
    expect(ctx.body).toEqual({stopped:true})
    expect(request).toHaveBeenCalledTimes(1)
    expect(String(request.mock.calls[0][0])).toContain('sqladmin')
  })

  it('rejects unauthorized attempts to stop the database', async () => {
    const request = vi.fn()
    vi.stubGlobal('fetch', request)
    const { lifecycleMiddleware } = await import('../src/lifecycle.js')
    const ctx = context('/api/lifecycle/idle', '')
    await lifecycleMiddleware(ctx as never, vi.fn())
    expect(ctx.status).toBe(401)
    expect(request).not.toHaveBeenCalled()
  })

  it('retries enqueue failures on the next wake request', async () => {
    const request = vi.fn(async () => new Response('{}',{status:403}))
    vi.stubGlobal('fetch', request)
    const { lifecycleMiddleware } = await import('../src/lifecycle.js')
    for (let count = 0; count < 2; count++) {
      await expect(lifecycleMiddleware(context('/api/wake') as never, vi.fn()))
        .rejects.toThrow('Could not schedule idle check (403)')
    }
    expect(request).toHaveBeenCalledTimes(2)
  })
})
