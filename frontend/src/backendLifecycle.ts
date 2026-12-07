import { ref } from 'vue'

export const backendLifecycleEnabled = import.meta.env.VITE_BACKEND_LIFECYCLE === 'true'
const apiBase = (import.meta.env.VITE_LIFECYCLE_BASE_URL || '/api').replace(/\/$/, '')
const readyForMs = 20 * 60 * 1000
const startTimeoutMs = 15 * 60 * 1000

export const initializingBackend = ref(false)
let readyAt = 0
let pending: Promise<void> | undefined

async function pollReadiness() {
  const deadline = Date.now() + startTimeoutMs
  while (Date.now() < deadline) {
    try {
      const response = await fetch(`${apiBase}/lifecycle/wake`, {
        method: 'POST',
        cache: 'no-store',
        signal: AbortSignal.timeout(20_000),
      })
      if (response.status === 200) {
        const status = (await response.json()) as { ready?: boolean }
        if (status.ready) {
          readyAt = Date.now()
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
