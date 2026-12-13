import { describe, expect, it } from 'vitest'
import { normalizeError } from '../src/utils/errors.js'

describe('normalizing errors from external services', () => {
  it('preserves actual errors, including custom classes and HTTP status', () => {
    class IndexingError extends Error { code = 'sexual_content'; status = 400 }
    const error = new IndexingError('blocked')
    expect(normalizeError(error)).toBe(error)
    expect(normalizeError(error).status).toBe(400)
    expect(normalizeError(error)).toBeInstanceOf(IndexingError)
  })
  it('preserves details from plain HTTP error objects without trusting arbitrary properties', () => {
    const error = normalizeError({ message: 'Not found', statusCode: 404, code: 'ENOENT', stack: 'source stack' })
    expect(error.message).toBe('Not found')
    expect(error.statusCode).toBe(404)
    expect(error.code).toBe('ENOENT')
    expect(error.stack).toBe('source stack')
    expect(normalizeError({ status: '500' }).status).toBeUndefined()
  })
  it('handles thrown strings, null and unknown values', () => {
    expect(normalizeError('upstream unavailable').message).toBe('upstream unavailable')
    expect(normalizeError(null).message).toBe('Unknown error')
    expect(normalizeError({}).message).toBe('Unknown error')
  })
})
