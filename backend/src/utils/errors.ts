export type ApplicationError = Error & { status?: number; statusCode?: number; code?: string }

/** Preserve native/HTTP errors, and safely handle strings or objects thrown by external code. */
export function normalizeError(value: unknown): ApplicationError {
  if (value instanceof Error) return value
  if (value && typeof value === 'object') {
    const data = value as Record<string, unknown>
    const error: ApplicationError = new Error(typeof data.message === 'string' ? data.message : 'Unknown error')
    if (typeof data.stack === 'string') error.stack = data.stack
    if (typeof data.name === 'string') error.name = data.name
    if (typeof data.status === 'number') error.status = data.status
    if (typeof data.statusCode === 'number') error.statusCode = data.statusCode
    if (typeof data.code === 'string') error.code = data.code
    return error
  }
  return new Error(typeof value === 'string' ? value : 'Unknown error')
}
