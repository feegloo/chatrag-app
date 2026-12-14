import request from 'supertest'
import Koa from 'koa'
import bodyParser from 'koa-bodyparser'
import { beforeEach, describe, expect, it, vi } from 'vitest'
const state = vi.hoisted(() => ({ id: 'publictest123456', isPublic: false, messages: [] as Array<Record<string, unknown>> }))
vi.mock('../src/db.js', () => ({ query: vi.fn(async (sql: string, values: unknown[] = []) => {
  if (sql.includes('FROM conversation_access_tokens')) {
    const role = values[1] === 'owner-secret' ? 'owner' : values[1] === 'editor-secret' ? 'editor' : undefined
    return { rows: role && values[0] === state.id && (!sql.includes('conversation.is_public = TRUE') || (state.isPublic && role === 'owner')) ? [{ role }] : [] }
  }
  if (sql.startsWith('UPDATE conversations SET is_public')) {
    state.isPublic = values[1] as boolean
    return { rows: [{ id: state.id, is_public: state.isPublic }] }
  }
  if (sql.includes('INSERT INTO conversation_messages')) {
    state.messages.push({ id: values[0], conversation_id: values[1], role: values[2], content: values[3], citations_json: JSON.parse(values[4] as string), user_id: 0 })
    return { rows: [] }
  }
  if (sql.startsWith('UPDATE conversation_messages SET content = $3')) {
    const message = state.messages.find(m => m.id === values[0] && m.conversation_id === values[1] && m.content === values[3] && !m.is_internal)
    if (!message) return { rows: [] }
    message.content = values[2]
    return { rows: [{ id: message.id }] }
  }
  if (sql.includes('SELECT m.id, m.conversation_id')) return { rows: state.messages.filter(m => m.id === values[0]) }
  if (sql.includes('COUNT(')) return { rows: [] }
  if (sql.includes('FROM conversations') && sql.includes('WHERE id = $1')) return { rows: [{ id: state.id, display_name: 'Visibility test', is_public: state.isPublic, status: 'ready', storage_namespace: state.id, vector_collection_name: 'test', parent_message_id: null, parent_conversation_id: null }] }
  if (sql.includes('FROM conversation_messages') && !sql.includes('internal_kind')) return { rows: state.messages }
  if (sql.includes('FROM uploaded_files') || sql.includes('FROM access_requests') || sql.includes('internal_kind')) return { rows: [] }
  throw new Error('Unexpected SQL: '+sql)
}) }))
vi.mock('../src/python/answering.js', () => ({ answerQuestion: vi.fn(async () => ({ parsedJson: { answer: 'Public control answer', citations: [] } })) }))
vi.mock('../src/python/reindex.js', () => ({ ensureCollectionIndexed: vi.fn(async () => {}) }))
vi.mock('../src/storage/gcs-storage.js', () => ({ restoreIndexingArtifacts: vi.fn(async () => {}), uploadLocalFileToGcs: vi.fn() }))
vi.mock('../src/utils/inspired-image.js', async (original) => ({ ...(await original() as object), isEligibleForImageAugmentation: () => false }))
import { conversationsRouter } from '../src/routes/conversations.js'
import { askRouter } from '../src/routes/ask.js'
const app = new Koa().use(bodyParser()).use(conversationsRouter.routes()).use(askRouter.routes()).callback()
const url = () => `/conversations/${state.id}`
beforeEach(() => {
  state.isPublic = false
  state.messages = [
    { id: 'welcome123456789', conversation_id: state.id, role: 'assistant', content: 'Document introduction', citations_json: null, user_id: 0 },
    { id: 'question12345678', conversation_id: state.id, role: 'user', content: 'Private question', citations_json: null, user_id: 0 },
    { id: 'answer1234567890', conversation_id: state.id, role: 'assistant', content: 'Private answer', citations_json: null, user_id: 0 },
  ]
})
describe('conversation public/private access', () => {
  it('keeps private history behind the token and exposes only the welcome to visitors', async () => {
    const guest = await request(app).get(url())
    expect(guest.status).toBe(200)
    expect(guest.body.isPublic).toBe(false)
    expect(guest.body.messages.map((m: { content: string }) => m.content)).toEqual(['Document introduction'])
    expect(guest.headers['cache-control']).toBe('private, no-store')
    const owner = await request(app).get(url()).set('x-conversation-token', 'owner-secret')
    expect(owner.body.messages).toHaveLength(3)
  })
  it('allows only the owner to change visibility in either direction', async () => {
    for (const token of ['', 'wrong-secret', 'editor-secret']) expect((await request(app).patch(url()+'/visibility').set('x-conversation-token', token).send({ isPublic: true })).status).toBe(403)
    const opened = await request(app).patch(url()+'/visibility').set('x-conversation-token', 'owner-secret').send({ isPublic: true })
    expect(opened.status).toBe(200)
    expect(opened.body).toEqual({ conversationId: state.id, isPublic: true })
    for (const token of ['', 'wrong-secret', 'editor-secret']) expect((await request(app).patch(url()+'/visibility').set('x-conversation-token', token).send({ isPublic: false })).status).toBe(403)
    expect((await request(app).patch(url()+'/visibility').set('x-conversation-token', 'owner-secret').send({ isPublic: false })).status).toBe(200)
    expect(state.isPublic).toBe(false)
  })
  it('rejects invalid visibility values', async () => {
    expect((await request(app).patch(url()+'/visibility').set('x-conversation-token', 'owner-secret').send({ isPublic: 'true' })).status).toBe(400)
    expect(state.isPublic).toBe(false)
  })
  it('requires the correct public link token, keeps prompts in the same conversation, and revokes access when private', async () => {
    expect((await request(app).post('/ask').send({ conversationId: state.id, question: 'Control question' })).status).toBe(403)
    await request(app).patch(url()+'/visibility').set('x-conversation-token', 'owner-secret').send({ isPublic: true })
    for (const token of ['', 'wrong-secret', 'editor-secret']) {
      const visitor = await request(app).get(url()).set('x-conversation-share-token', token)
      expect(visitor.body.messages).toHaveLength(1)
      expect(visitor.body.role).toBe('viewer')
      expect((await request(app).post('/ask').set('x-conversation-share-token', token).send({ conversationId: state.id, question: 'Not permitted' })).status).toBe(403)
    }
    const guest = await request(app).get(url()).set('x-conversation-share-token', 'owner-secret')
    expect(guest.body.messages).toHaveLength(3)
    expect(guest.body.role).toBe('participant')
    expect((await request(app).patch(url()+'/visibility').set('x-conversation-share-token', 'owner-secret').send({ isPublic: false })).status).toBe(403)
    expect((await request(app).patch(url()+'/name').send({ displayName: 'Unauthorized rename' })).status).toBe(403)
    expect((await request(app).post(url()+'/reindex').send({})).status).toBe(403)
    expect((await request(app).post(url()+'/files').attach('files', Buffer.from('not allowed'), 'test.txt')).status).toBe(403)
    const answer = await request(app).post('/ask').set('x-conversation-share-token', 'owner-secret').send({ conversationId: state.id, question: 'Control question' })
    expect(answer.status).toBe(200)
    expect(answer.body.answer).toBe('Public control answer')
    expect(state.messages).toHaveLength(5)
    expect(state.messages.every(m => m.conversation_id === state.id)).toBe(true)
    await request(app).patch(url()+'/visibility').set('x-conversation-token', 'owner-secret').send({ isPublic: false })
    expect((await request(app).get(url()).set('x-conversation-share-token', 'owner-secret')).body.messages).toHaveLength(1)
    expect((await request(app).post('/ask').set('x-conversation-share-token', 'owner-secret').send({ conversationId: state.id, question: 'No longer allowed' })).status).toBe(403)
    expect(state.messages).toHaveLength(5)
  })
})


describe('message editing', () => {
  const editUrl = () => url() + '/messages/welcome123456789'
  it('lets owners and editors save exact Markdown while preserving citations and identity', async () => {
    const citations = [{ fileName: 'lalka.pdf', chunkId: 'original', citationNumber: 4 }]
    state.messages[0].citations_json = citations
    for (const token of ['owner-secret', 'editor-secret']) {
      const originalContent = state.messages[0].content
      const content = `## Poprawiony odcinek\n\nTekst [source:4] ${token}`
      const result = await request(app).patch(editUrl()).set('x-conversation-token', token).send({ content, originalContent })
      expect(result.status).toBe(200)
      expect(result.body).toEqual({ id: 'welcome123456789', content })
      expect(state.messages[0].citations_json).toBe(citations)
      expect(state.messages).toHaveLength(3)
      expect((await request(app).get(url()).set('x-conversation-token', token)).body.messages[0].content).toBe(content)
    }
  })
  it('rejects viewers and invalid credentials', async () => {
    state.isPublic = true
    for (const headers of [{}, { 'x-conversation-token': 'wrong' }, { 'x-conversation-share-token': 'wrong-secret' }, { 'x-conversation-share-token': 'editor-secret' }]) {
      const result = await request(app).patch(editUrl()).set(headers).send({ content: 'Unauthorized', originalContent: 'Document introduction' })
      expect(result.status).toBe(403)
    }
    expect(state.messages[0].content).toBe('Document introduction')
  })
  it('lets a valid URL token edit user and assistant messages without IndexedDB credentials', async () => {
    state.isPublic = true
    for (const message of state.messages) {
      const originalContent = String(message.content)
      const content = originalContent + ' - edited through public link'
      const result = await request(app).patch(url() + '/messages/' + message.id)
        .set('x-conversation-share-token', 'owner-secret').send({ content, originalContent })
      expect(result.status).toBe(200)
      expect(result.body).toEqual({ id: message.id, content })
    }
    expect(state.messages).toHaveLength(3)
    expect((await request(app).patch(url() + '/visibility').set('x-conversation-share-token', 'owner-secret')
      .send({ isPublic: false })).status).toBe(403)
  })
  it('revokes URL-token editing when private and retains conflict and message-boundary checks', async () => {
    const edit = (content = 'Changed', originalContent = 'Document introduction') => request(app).patch(editUrl())
      .set('x-conversation-share-token', 'owner-secret').send({ content, originalContent })
    expect((await edit()).status).toBe(403)
    state.isPublic = true
    expect((await edit('Changed', 'Outdated content')).status).toBe(409)
    state.messages[0].conversation_id = 'anotherconversation'
    expect((await edit()).status).toBe(404)
    state.messages[0].conversation_id = state.id
    state.isPublic = false
    expect((await edit()).status).toBe(403)
    expect(state.messages[0].content).toBe('Document introduction')
  })
  it('does not edit a message from another conversation', async () => {
    state.messages[0].conversation_id = 'anotherconversation'
    expect((await request(app).patch(editUrl()).set('x-conversation-token', 'owner-secret').send({ content: 'Wrong conversation', originalContent: 'Document introduction' })).status).toBe(404)
    expect(state.messages[0].content).toBe('Document introduction')
  })
  it('rejects invalid input and stale edits without overwriting content', async () => {
    for (const content of ['', '  ', 12, null]) {
      expect((await request(app).patch(editUrl()).set('x-conversation-token', 'owner-secret').send({ content, originalContent: 'Document introduction' })).status).toBe(400)
    }
    expect((await request(app).patch(editUrl()).set('x-conversation-token', 'owner-secret').send({ content: 'New', originalContent: 'Stale content' })).status).toBe(409)
    expect(state.messages[0].content).toBe('Document introduction')
    state.messages[0].is_internal = true
    expect((await request(app).patch(editUrl()).set('x-conversation-token', 'owner-secret').send({ content: 'New', originalContent: 'Document introduction' })).status).toBe(409)
  })
})
