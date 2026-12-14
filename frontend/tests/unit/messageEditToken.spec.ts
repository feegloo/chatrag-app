import { beforeEach, describe, expect, it, vi } from 'vitest'
const { patch } = vi.hoisted(() => ({ patch: vi.fn(async () => ({ data: { id: 'message', content: 'Edited' } })) }))
vi.mock('axios', () => ({
  default: { create: () => ({ patch, interceptors: { request: { use: vi.fn() } } }) },
  AxiosError: class extends Error {},
}))
vi.mock('../../src/utils/database', () => ({ ConversationTokensTable: { getAllIds: async () => [], get: async () => '', set: vi.fn() } }))
vi.mock('../../src/backendLifecycle', () => ({ waitForBackend: vi.fn() }))
import { editConversationMessage, initTokensCache } from '../../src/api'
import { canEditConversationMessages, setConversationShareToken } from '../../src/utils/conversationShare'

beforeEach(() => { patch.mockClear(); setConversationShareToken('linked', '') })
describe('message editing through a URL token', () => {
  it('sends the URL credential when no author credential exists in IndexedDB', async () => {
    await initTokensCache()
    setConversationShareToken('linked', 'link-secret')
    await editConversationMessage('linked', 'message', 'Edited', 'Original')
    expect(patch).toHaveBeenCalledWith('/conversations/linked/messages/message',
      { content: 'Edited', originalContent: 'Original' },
      { headers: { 'x-conversation-share-token': 'link-secret' } })
  })
  it('shows editing for a validated public-link participant, never a visitor or private link', () => {
    expect(canEditConversationMessages({ role: 'participant', isPublic: true })).toBe(true)
    expect(canEditConversationMessages({ role: 'participant', isPublic: false })).toBe(false)
    expect(canEditConversationMessages({ role: 'viewer', isPublic: true })).toBe(false)
    expect(canEditConversationMessages({ role: 'owner', isPublic: false })).toBe(true)
    expect(canEditConversationMessages({ role: 'editor', isPublic: false })).toBe(true)
  })
  it('does not reuse a URL token in another conversation', async () => {
    setConversationShareToken('linked', 'link-secret')
    await editConversationMessage('different', 'message', 'Edited', 'Original')
    expect(patch).toHaveBeenCalledWith('/conversations/different/messages/message',
      { content: 'Edited', originalContent: 'Original' }, { headers: {} })
  })
})
