import { describe, expect, it } from 'vitest'
import { isPrivateVisitor } from '../../src/utils/conversationVisibility'

describe('public prompts keep the conversation ID', () => {
  it('forks for visitors without a valid credential even when the conversation is public', () => {
    const guest = { role: 'viewer' as const, isPublic: false, parentMessageId: null, parentConversationId: null }
    expect(isPrivateVisitor(guest)).toBe(true)
    expect(isPrivateVisitor({ ...guest, isPublic: true })).toBe(true)
    expect(isPrivateVisitor({ ...guest, role: 'participant', isPublic: true })).toBe(false)
    expect(isPrivateVisitor({ ...guest, role: 'owner' })).toBe(false)
    expect(isPrivateVisitor({ ...guest, role: 'editor' })).toBe(false)
    expect(isPrivateVisitor({ ...guest, parentConversationId: 'original' })).toBe(true)
  })
})
