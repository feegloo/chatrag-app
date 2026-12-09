import { describe, expect, it } from 'vitest'
import { buildConversationShareUrl, getConversationShareToken, setConversationShareToken } from '../../src/utils/conversationShare'

describe('conversation capability links', () => {
  it('only adds the token for a public conversation with a known credential', () => {
    expect(buildConversationShareUrl('https://chatrag.app', 'example', false, 'secret')).toBe('https://chatrag.app/c/example')
    expect(buildConversationShareUrl('https://chatrag.app', 'example', true, 'secret')).toBe('https://chatrag.app/c/example?t=secret')
    expect(buildConversationShareUrl('https://chatrag.app', 'example', true, '')).toBe('https://chatrag.app/c/example')
  })
  it('scopes incoming credentials to the linked conversation and clears them for a bare URL', () => {
    setConversationShareToken('example', 'secret')
    expect(getConversationShareToken('example')).toBe('secret')
    expect(getConversationShareToken('other')).toBe('')
    setConversationShareToken('example', '')
    expect(getConversationShareToken('example')).toBe('')
  })
})
