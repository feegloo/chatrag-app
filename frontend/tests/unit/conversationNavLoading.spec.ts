import { mount, flushPromises } from '@vue/test-utils'
import { nextTick } from 'vue'
import { describe, expect, it, vi } from 'vitest'
import ConversationNav from '../../src/components/ConversationNav.vue'
import { listMyConversations } from '../../src/api'

vi.mock('../../src/api', () => ({ getConversation: vi.fn(), listMyConversations: vi.fn() }))
vi.mock('vue-router', () => ({ useRoute: () => ({ path: '/', params: {}, query: {} }), useRouter: () => ({}) }))
vi.mock('../../src/composables/useGlobalSSE', () => ({
  useSSERegistry: () => ({ getSSE: vi.fn(), releaseSSE: vi.fn() }),
}))

describe('conversation list loading indicator', () => {
  it('shows loading while the request is pending and replaces it with the list', async () => {
    vi.stubGlobal('Worker', class { terminate() {} })
    let resolveList!: (value: unknown[]) => void
    vi.mocked(listMyConversations).mockReturnValue(new Promise(resolve => { resolveList = resolve }) as never)
    const wrapper = mount(ConversationNav, {
      props: { collapsed: false },
      global: { stubs: { DonateWidget: true, RouterLink: { template: '<a><slot /></a>' } } },
    })
    await nextTick()
    expect(wrapper.find('[role="status"]').attributes('aria-label')).toBe('Loading conversations')
    expect(wrapper.text()).not.toContain('No conversations yet')
    resolveList([{ conversationId:'example',displayName:'Lalka',status:'ready',fileNames:[] }])
    await flushPromises()
    expect(wrapper.find('[role="status"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('Lalka')
    wrapper.unmount()
    vi.unstubAllGlobals()
  })
})
