import { mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import ConversationHeader from '../../src/components/ConversationHeader.vue'
import { setConversationShareToken } from '../../src/utils/conversationShare'

vi.mock('floating-vue', () => ({ VTooltip: { template: '<div><slot /></div>' } }))
vi.mock('../../src/api', () => ({ getConversationToken: () => 'owner-secret', renameConversation: vi.fn() }))
const writeText = vi.fn(async () => {})
beforeEach(() => {
  writeText.mockClear()
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } })
})
describe('conversation share button', () => {
  it('copies a bare private URL and appends the stored token after publishing', async () => {
    const wrapper = mount(ConversationHeader, { props: {
      conversationId: 'example', conversationTitle: 'Example', canUpload: true,
      status: { conversationId: 'example', displayName: null, status: 'ready', role: 'owner', isPublic: false, parentMessageId: null, parentConversationId: null, files: [], messages: [], accessRequests: [] },
    } })
    await wrapper.get('button.add-btn').trigger('click')
    expect(writeText).toHaveBeenLastCalledWith(`${window.location.origin}/c/example`)
    await wrapper.setProps({ status: { ...wrapper.props('status'), isPublic: true } })
    await wrapper.get('button.add-btn').trigger('click')
    expect(writeText).toHaveBeenLastCalledWith(`${window.location.origin}/c/example?t=owner-secret`)
    setConversationShareToken('example', 'received-token')
    await wrapper.setProps({ status: { ...wrapper.props('status'), role: 'participant' } })
    await wrapper.get('button.add-btn').trigger('click')
    expect(writeText).toHaveBeenLastCalledWith(`${window.location.origin}/c/example?t=received-token`)
    await wrapper.setProps({ status: { ...wrapper.props('status'), role: 'viewer' } })
    await wrapper.get('button.add-btn').trigger('click')
    expect(writeText).toHaveBeenLastCalledWith(`${window.location.origin}/c/example`)
    wrapper.unmount()
  })
})
