import { ref } from 'vue'

export const backendLifecycleEnabled = import.meta.env.VITE_BACKEND_LIFECYCLE === 'true'
const apiBase = (import.meta.env.VITE_LIFECYCLE_BASE_URL || '/api').replace(/\/$/, '')
const backendApiBase = (import.meta.env.VITE_API_BASE_URL || '/api').replace(/\/$/, '')
const readyForMs = 20 * 60 * 1000
const startTimeoutMs = 15 * 60 * 1000

export const initializingBackend = ref(false)
let readyAt = 0
let pending: Promise<void> | undefined
let lastActivitySignalAt = 0
let activitySignal: Promise<void> | undefined

async function pollReadiness() {
  const deadline = Date.now() + startTimeoutMs
  let wakeAccepted = false
  while (Date.now() < deadline) {
    try {
      const response = await fetch(wakeAccepted ? `${backendApiBase}/lifecycle/ready` : `${apiBase}/lifecycle/wake`, {
        method: wakeAccepted ? 'GET' : 'POST',
        cache: 'no-store',
        signal: AbortSignal.timeout(20_000),
      })
      if (response.ok) {
        wakeAccepted = true
        const status = (await response.json()) as { ready?: boolean }
        if (status.ready) {
          readyAt = Date.now()
          lastActivitySignalAt = readyAt
          return
        }
      }
    } catch {
      // Cloud Run startup and temporary network errors both get another attempt.
    }
    await new Promise((resolve) => setTimeout(resolve, 6000 + Math.random() * 2000))
  }
  throw new Error('Backend services are taking too long to start. Please try again.')
}

export function waitForBackend(): Promise<void> {
  if (!backendLifecycleEnabled || Date.now() - readyAt < readyForMs) return Promise.resolve()
  if (pending) return pending
  initializingBackend.value = true
  pending = pollReadiness().finally(() => {
    initializingBackend.value = false
    pending = undefined
  })
  return pending
}

// Activity uses a separate, coalesced request. Normal API responses never
// wait for this bookkeeping, and an idle page does not send heartbeats.
function sendActivitySignal(): Promise<void> {
  if (activitySignal) return activitySignal
  lastActivitySignalAt = Date.now()
  activitySignal = fetch(`${apiBase}/lifecycle/wake`, {
    method: 'POST',
    cache: 'no-store',
    signal: AbortSignal.timeout(20_000),
  }).then(async (response) => {
    if (!response.ok) throw new Error('Activity signal failed')
    const status = (await response.json()) as { ready?: boolean }
    if (status.ready) readyAt = Date.now()
    else readyAt = 0
  }).catch(() => {
    // Keep the rate limit during outages; the next activity window can retry.
  }).finally(() => { activitySignal = undefined })
  return activitySignal
}

export function installBackendActivitySignals(): () => void {
  if (!backendLifecycleEnabled) return () => {}
  let timer: ReturnType<typeof setTimeout> | undefined
  const onActivity = () => {
    if (pending || timer || document.visibilityState === 'hidden') return
    const delay = Math.max(0, lastActivitySignalAt + 60_000 - Date.now())
    timer = setTimeout(() => {
      timer = undefined
      if (!pending) void sendActivitySignal()
    }, delay)
  }
  window.addEventListener('pointerdown', onActivity, { passive: true })
  window.addEventListener('keydown', onActivity, { passive: true })
  window.addEventListener('scroll', onActivity, { passive: true, capture: true })
  return () => {
    if (timer) clearTimeout(timer)
    window.removeEventListener('pointerdown', onActivity)
    window.removeEventListener('keydown', onActivity)
    window.removeEventListener('scroll', onActivity, true)
  }
}
