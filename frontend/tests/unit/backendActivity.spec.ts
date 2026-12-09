import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

let cleanup: (() => void) | undefined
beforeEach(() => {
  vi.resetModules()
  vi.useFakeTimers()
  vi.setSystemTime(new Date('2026-12-08T17:00:00Z'))
  vi.stubGlobal('AbortSignal', { timeout: () => undefined })
  vi.stubEnv('VITE_BACKEND_LIFECYCLE', 'true')
  vi.stubEnv('VITE_LIFECYCLE_BASE_URL', '/api')
  vi.stubEnv('VITE_API_BASE_URL', 'https://backend.test/api')
})
afterEach(() => {
  cleanup?.()
  cleanup = undefined
  vi.restoreAllMocks()
  vi.unstubAllEnvs()
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

describe('separate lifecycle activity signals', () => {
  it('sends one accepted wake request and then only reads backend readiness', async () => {
    vi.spyOn(Math, 'random').mockReturnValue(0)
    const request = vi.fn()
      .mockResolvedValueOnce({ status: 202, ok: true, json: async () => ({ ready: false }) })
      .mockResolvedValueOnce({ status: 503, ok: false })
      .mockResolvedValueOnce({ status: 200, ok: true, json: async () => ({ ready: true }) })
    vi.stubGlobal('fetch', request)
    const { waitForBackend } = await import('../../src/backendLifecycle')
    const started = waitForBackend()
    await vi.advanceTimersByTimeAsync(12_000)
    await started
    expect(request.mock.calls.map(([url, init]) => [url, init.method])).toEqual([
      ['/api/wake', 'POST'],
      ['https://backend.test/api/lifecycle/ready', 'GET'],
      ['https://backend.test/api/lifecycle/ready', 'GET'],
    ])
  })

  it('retries an unaccepted wake during shutdown, then switches to read-only readiness', async () => {
    vi.spyOn(Math, 'random').mockReturnValue(0)
    const request = vi.fn()
      .mockResolvedValueOnce({ status: 503, ok: false })
      .mockResolvedValueOnce({ status: 202, ok: true, json: async () => ({ready:false}) })
      .mockResolvedValueOnce({ status: 200, ok: true, json: async () => ({ready:true}) })
    vi.stubGlobal('fetch', request)
    const { waitForBackend } = await import('../../src/backendLifecycle')
    const started = waitForBackend()
    await vi.advanceTimersByTimeAsync(12_000)
    await started
    expect(request.mock.calls.map(([url, init]) => [url, init.method])).toEqual([
      ['/api/wake', 'POST'], ['/api/wake', 'POST'],
      ['https://backend.test/api/lifecycle/ready', 'GET'],
    ])
  })

  it('shares the initial wake and coalesces interaction bursts into one signal per minute', async () => {
    const request = vi.fn(async (_url: string, _init?: RequestInit) => ({ status: 200, ok: true, json: async () => ({ ready: true }) }))
    vi.stubGlobal('fetch', request)
    const { waitForBackend, installBackendActivitySignals } = await import('../../src/backendLifecycle')
    cleanup = installBackendActivitySignals()
    await Promise.all([waitForBackend(), waitForBackend(), waitForBackend()])
    expect(request).toHaveBeenCalledTimes(1)
    for (let i = 0; i < 100; i++) window.dispatchEvent(new Event('pointerdown'))
    await vi.advanceTimersByTimeAsync(59_999)
    expect(request).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(1)
    expect(request).toHaveBeenCalledTimes(2)
    expect(request.mock.calls.every(([url]) => url === '/api/wake')).toBe(true)
    await Promise.all([waitForBackend(), waitForBackend()])
    expect(request).toHaveBeenCalledTimes(2)
    for (let i = 0; i < 100; i++) window.dispatchEvent(new Event('keydown'))
    await vi.advanceTimersByTimeAsync(60_000)
    expect(request).toHaveBeenCalledTimes(3)
  })

  it('retains the activity rate limit after a failed signal', async () => {
    const request = vi.fn()
      .mockResolvedValueOnce({ status: 200, ok: true, json: async () => ({ ready: true }) })
      .mockRejectedValueOnce(new Error('temporary network failure'))
      .mockResolvedValue({ status: 200, ok: true, json: async () => ({ ready: true }) })
    vi.stubGlobal('fetch', request)
    const { waitForBackend, installBackendActivitySignals } = await import('../../src/backendLifecycle')
    cleanup = installBackendActivitySignals()
    await waitForBackend()
    window.dispatchEvent(new Event('pointerdown'))
    await vi.advanceTimersByTimeAsync(60_000)
    expect(request).toHaveBeenCalledTimes(2)
    for (let i = 0; i < 100; i++) window.dispatchEvent(new Event('pointerdown'))
    await vi.advanceTimersByTimeAsync(59_999)
    expect(request).toHaveBeenCalledTimes(2)
    await vi.advanceTimersByTimeAsync(1)
    expect(request).toHaveBeenCalledTimes(3)
  })

  it('does not keep waking an idle page', async () => {
    const request = vi.fn(async () => ({ status: 200, ok: true, json: async () => ({ ready: true }) }))
    vi.stubGlobal('fetch', request)
    const { waitForBackend, installBackendActivitySignals } = await import('../../src/backendLifecycle')
    cleanup = installBackendActivitySignals()
    await waitForBackend()
    await vi.advanceTimersByTimeAsync(40 * 60_000)
    expect(request).toHaveBeenCalledTimes(1)
    await waitForBackend()
    expect(request).toHaveBeenCalledTimes(2)
  })
})
