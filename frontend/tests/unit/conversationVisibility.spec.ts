import { describe, expect, it } from 'vitest'
import { isPrivateVisitor } from '../../src/utils/conversationVisibility'

describe('public prompts keep the conversation ID', () => {
  it('only forks a private root conversation for a tokenless visitor', () => {
    const guest = { role: 'viewer' as const, isPublic: false, parentMessageId: null, parentConversationId: null }
    expect(isPrivateVisitor(guest)).toBe(true)
    expect(isPrivateVisitor({ ...guest, isPublic: true })).toBe(false)
    expect(isPrivateVisitor({ ...guest, role: 'owner' })).toBe(false)
    expect(isPrivateVisitor({ ...guest, role: 'editor' })).toBe(false)
    expect(isPrivateVisitor({ ...guest, parentConversationId: 'original' })).toBe(false)
  })
})
