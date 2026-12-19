import { PGlite } from '@electric-sql/pglite'
import request from 'supertest'
import Koa from 'koa'
import bodyParser from 'koa-bodyparser'
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { MESSAGE_SCHEMA_SQL } from '../src/message-schema.js'

const state = vi.hoisted(() => ({ db: null as PGlite | null }))
vi.mock('../src/db.js', () => ({
  query: (sql: string, values: unknown[] = []) => state.db!.query(sql, values),
  withMessageTransaction: (work: (client: unknown) => Promise<unknown>) => state.db!.transaction(work),
}))
import { conversationsRouter } from '../src/routes/conversations.js'
import { setConversationResponseDisabled, getConversation, getMessageById, insertConversationMessage, moveConversationResponse } from '../src/repositories/conversations.js'
import { buildChatHistory, getWelcomeMessages } from '../src/utils/chat-history.js'
import { visibleConversationMessages } from '../src/utils/conversation-access.js'

const cid = 'conversation1234'
const prompt = 'prompt1234567890'
const answer = 'answer1234567890'
const app = new Koa().use(bodyParser()).use(conversationsRouter.routes()).callback()
const url = (id = answer) => `/conversations/${cid}/messages/${id}`
const disableResponse = (conversationId: string, messageId: string) => setConversationResponseDisabled(conversationId, messageId, true)
const disableRequest = (id = answer) => request(app).post(url(id) + '/state').send({ disabled: true })
beforeAll(async () => {
  state.db = new PGlite()
  await state.db.exec(`
    CREATE TABLE conversations (id TEXT PRIMARY KEY, salt TEXT, display_name TEXT, is_public BOOLEAN DEFAULT FALSE, status TEXT DEFAULT 'ready', storage_namespace TEXT, vector_collection_name TEXT, indexing_mode TEXT, error_message TEXT, parent_message_id TEXT, parent_conversation_id TEXT, updated_at TIMESTAMPTZ DEFAULT NOW());
    CREATE TABLE conversation_messages (id TEXT PRIMARY KEY, conversation_id TEXT, role TEXT, content TEXT, citations_json JSONB, user_id INT DEFAULT 0, is_internal BOOLEAN DEFAULT FALSE, internal_kind TEXT, created_at TIMESTAMPTZ DEFAULT NOW());
    CREATE TABLE conversation_access_tokens (token TEXT, conversation_id TEXT, role TEXT);
    CREATE TABLE uploaded_files (id TEXT, conversation_id TEXT, original_name TEXT, stored_name TEXT, mime_type TEXT, size_bytes INT, storage_key TEXT, metadata_json JSONB, created_at TIMESTAMPTZ);
    CREATE TABLE access_requests (id TEXT, conversation_id TEXT, display_name TEXT, status TEXT, editor_token TEXT, created_at TIMESTAMPTZ);
  `)
  await state.db.exec(MESSAGE_SCHEMA_SQL)
}, 30_000)
afterAll(async () => { await state.db?.close() })
beforeEach(async () => {
  await state.db!.exec(`TRUNCATE conversations, conversation_messages, conversation_access_tokens;
    INSERT INTO conversations (id, display_name, storage_namespace) VALUES ('${cid}', 'Book', '${cid}'), ('anotherconv12345', 'Other', 'anotherconv12345');
    INSERT INTO conversation_access_tokens VALUES ('owner-secret', '${cid}', 'owner'), ('editor-secret', '${cid}', 'editor');
    INSERT INTO conversation_messages (id, conversation_id, role, content, created_at) VALUES
      ('welcome123456789', '${cid}', 'assistant', 'Introduction', '2026-01-01'),
      ('${prompt}', '${cid}', 'user', 'Prompt', '2026-01-02'),
      ('concurrent123456', '${cid}', 'user', 'Different concurrent prompt', '2026-01-03'),
      ('${answer}', '${cid}', 'assistant', 'Response', '2026-01-04');
    UPDATE conversation_messages SET citations_json = '{"_uploadedFileNames":["book.pdf"]}' WHERE id = 'welcome123456789';
    UPDATE conversation_messages SET prompt_message_id = '${prompt}' WHERE id = '${answer}';`)
})
describe('disabling model responses', () => {
  it('atomically flags the linked pair, excludes it from model history and preserves /m/ access', async () => {
    const response = await disableRequest().set('x-conversation-token', 'owner-secret')
    expect(response.status).toBe(200)
    expect(response.body.ids.sort()).toEqual([answer, prompt].sort())
    const stored = await getMessageById(answer)
    expect(stored.disabled).toBe(true)
    const direct = await request(app).get(`/messages/${answer}`)
    expect(direct.status).toBe(200)
    expect(direct.body.content).toBe('Response')
    const conversation = await getConversation(cid)
    expect(conversation.messages.map(m => m.id)).toEqual(['welcome123456789', 'concurrent123456'])
    expect(buildChatHistory(conversation.messages).map(m => m.content)).toEqual(['Different concurrent prompt'])
    expect(buildChatHistory([stored])).toEqual([])
    expect(getWelcomeMessages([{ ...stored, citations_json: { _uploadedFileNames: ['book.pdf'] } }])).toEqual([])
    expect((await disableRequest().set('x-conversation-token', 'owner-secret')).status).toBe(200)
  })
  it('rejects unauthorized, wrong-conversation, user and internal targets', async () => {
    expect((await disableRequest()).status).toBe(403)
    expect((await disableRequest().set('x-conversation-token', 'wrong')).status).toBe(403)
    expect((await disableRequest(prompt).set('x-conversation-token', 'owner-secret')).status).toBe(404)
    await state.db!.query('UPDATE conversation_messages SET conversation_id=$1 WHERE id=$2', ['anotherconv12345', answer])
    expect(await disableResponse(cid, answer)).toEqual([])
    await state.db!.query('UPDATE conversation_messages SET conversation_id=$1,is_internal=TRUE WHERE id=$2', [cid, answer])
    expect(await disableResponse(cid, answer)).toEqual([])
    expect((await request(app).get(`/messages/${answer}`)).status).toBe(404)
    expect((await getMessageById(prompt)).disabled).toBe(false)
  })
  it('allows editors and valid public participants but rejects revoked sharing', async () => {
    expect((await disableRequest().set('x-conversation-token', 'editor-secret')).status).toBe(200)
    await state.db!.query('UPDATE conversations SET is_public=TRUE WHERE id=$1', [cid])
    expect((await disableRequest().set('x-conversation-share-token', 'owner-secret')).status).toBe(200)
    await state.db!.query('UPDATE conversations SET is_public=FALSE WHERE id=$1', [cid])
    expect((await disableRequest().set('x-conversation-share-token', 'owner-secret')).status).toBe(403)
  })
  it('backfills legacy adjacent turns idempotently and does not expose a response after disabling the introduction', async () => {
    await state.db!.query("DELETE FROM conversation_messages WHERE id='concurrent123456'")
    await state.db!.query('UPDATE conversation_messages SET prompt_message_id=NULL, prompt_link_resolved=FALSE WHERE id=$1', [answer])
    await state.db!.exec(MESSAGE_SCHEMA_SQL)
    await state.db!.exec(MESSAGE_SCHEMA_SQL)
    expect((await getMessageById(answer)).prompt_message_id).toBe(prompt)
    await disableResponse(cid, 'welcome123456789')
    const conversation = await getConversation(cid)
    expect(visibleConversationMessages(conversation.conversation!, conversation.messages, 'viewer')).toEqual([])
    expect(await disableResponse(cid, answer)).toContain(prompt)
  })
  it('does not guess a legacy prompt when concurrent questions make the relation ambiguous', async () => {
    await state.db!.query('UPDATE conversation_messages SET prompt_message_id=NULL, prompt_link_resolved=FALSE WHERE id=$1', [answer])
    await state.db!.exec(MESSAGE_SCHEMA_SQL)
    expect((await getMessageById(answer)).prompt_message_id).toBeNull()
    await disableResponse(cid, 'welcome123456789')
    const conversation = await getConversation(cid)
    expect(visibleConversationMessages(conversation.conversation!, conversation.messages, 'viewer')).toEqual([])
    expect(await disableResponse(cid, answer)).toEqual([answer])
    expect((await getMessageById(prompt)).disabled).toBe(false)
    expect((await getMessageById('concurrent123456')).disabled).toBe(false)
  })
  it('stores the exact prompt relation on new responses, regardless of completion order', async () => {
    const id = await insertConversationMessage({ conversationId: cid, role: 'assistant', content: 'New response', promptMessageId: prompt })
    expect((await getMessageById(id)).prompt_message_id).toBe(prompt)
    expect(await disableResponse(cid, id)).toContain(prompt)
    expect((await getMessageById('concurrent123456')).disabled).toBe(false)
  })
  it('displays disabled pairs to authorized users, excludes them from model input and enables them immediately', async () => {
    const disabled = await request(app).post(url() + '/state').set('x-conversation-token', 'owner-secret').send({ disabled: true })
    expect(disabled.status).toBe(200)
    expect(disabled.body).toEqual({ ids: expect.arrayContaining([answer, prompt]), disabled: true })
    expect(disabled.body).not.toHaveProperty('deleted')
    const displayed = await request(app).get(`/conversations/${cid}`).set('x-conversation-token', 'owner-secret')
    expect(displayed.status).toBe(200)
    expect(displayed.body.messages.filter((m: { disabled: boolean }) => m.disabled).map((m: { id: string }) => m.id).sort()).toEqual([answer, prompt].sort())
    const all = await getConversation(cid, 'owner', true)
    expect(buildChatHistory(all.messages).map(m => m.content)).toEqual(['Different concurrent prompt'])
    expect((await getConversation(cid)).messages.some(m => m.id === answer)).toBe(false)
    expect((await getMessageById(answer)).content).toBe('Response')
    const enabled = await request(app).post(url() + '/state').set('x-conversation-token', 'owner-secret').send({ disabled: false })
    expect(enabled.status).toBe(200)
    expect(enabled.body.disabled).toBe(false)
    expect((await getMessageById(prompt)).disabled).toBe(false)
    expect(buildChatHistory((await getConversation(cid)).messages).map(m => m.content)).toContain('Response')
  })
  it('validates state and movement requests and their credentials', async () => {
    for (const action of ['state', 'move']) {
      expect((await request(app).post(url() + '/' + action).send({ disabled: true, direction: 'up' })).status).toBe(403)
      expect((await request(app).post(url() + '/' + action).set('x-conversation-token', 'owner-secret').send({})).status).toBe(400)
      expect((await request(app).post(url(prompt) + '/' + action).set('x-conversation-token', 'owner-secret').send({ disabled: true, direction: 'up' })).status).toBe(404)
    }
  })
  it('moves a disabled response and its exact prompt between neighbours, up and down, without changing other dates', async () => {
    await state.db!.exec(`
      INSERT INTO conversation_messages (id, conversation_id, role, content, created_at, prompt_message_id) VALUES
      ('prompt2222222222', '${cid}', 'user', 'Second prompt', '2026-01-05', NULL),
      ('answer2222222222', '${cid}', 'assistant', 'Second answer', '2026-01-06', 'prompt2222222222'),
      ('prompt3333333333', '${cid}', 'user', 'Third prompt', '2026-01-07', NULL),
      ('answer3333333333', '${cid}', 'assistant', 'Third answer', '2026-01-08', 'prompt3333333333');`)
    await disableResponse(cid, 'answer2222222222')
    const moved = await request(app).post(url('answer2222222222') + '/move').set('x-conversation-token', 'editor-secret').send({ direction: 'up' })
    expect(moved.status).toBe(200)
    expect(moved.body.ids).toEqual(['prompt2222222222', 'answer2222222222'])
    const afterUp = (await getConversation(cid, 'owner', true)).messages
    expect(afterUp.map(m => m.id)).toEqual(['welcome123456789', 'prompt2222222222', 'answer2222222222', prompt, 'concurrent123456', answer, 'prompt3333333333', 'answer3333333333'])
    const times = Object.fromEntries(afterUp.map(m => [m.id, new Date(m.created_at!).getTime()]))
    expect(times.prompt2222222222).toBeGreaterThan(times.welcome123456789)
    expect(times.answer2222222222).toBeLessThan(times[prompt])
    expect(times[prompt]).toBe(Date.parse('2026-01-02'))
    expect(times[answer]).toBe(Date.parse('2026-01-04'))
    expect(afterUp.find(m => m.id === 'answer2222222222')!.disabled).toBe(true)
    expect(buildChatHistory(afterUp).map(m => m.content)).not.toContain('Second answer')
    await moveConversationResponse(cid, 'answer2222222222', 'down')
    const afterDown = (await getConversation(cid, 'owner', true)).messages
    expect(afterDown.map(m => m.id)).toEqual(['welcome123456789', prompt, 'concurrent123456', answer, 'prompt2222222222', 'answer2222222222', 'prompt3333333333', 'answer3333333333'])
    expect(buildChatHistory(afterDown).map(m => m.content)).toEqual(['Prompt', 'Different concurrent prompt', 'Response', 'Third prompt', 'Third answer'])
    await moveConversationResponse(cid, 'answer2222222222', 'down')
    expect((await getConversation(cid, 'owner', true)).messages.slice(-2).map(m => m.id)).toEqual(['prompt2222222222', 'answer2222222222'])
    expect(await moveConversationResponse(cid, 'answer2222222222', 'down')).toEqual([])
    expect(await moveConversationResponse(cid, 'welcome123456789', 'down')).toEqual([])
  })
  it('preserves strict order when timestamps are equal or the midpoint gap is exhausted', async () => {
    await state.db!.exec(`DELETE FROM conversation_messages WHERE id='concurrent123456';
      INSERT INTO conversation_messages (id, conversation_id, role, content, created_at, prompt_message_id) VALUES
      ('prompt2222222222', '${cid}', 'user', 'Second prompt', '2026-01-01 00:00:00.000001+00', NULL),
      ('answer2222222222', '${cid}', 'assistant', 'Second answer', '2026-01-01 00:00:00.000002+00', 'prompt2222222222');`)
    await moveConversationResponse(cid, answer, 'up')
    const ordered = await state.db!.query<{ id: string }>('SELECT id FROM conversation_messages WHERE conversation_id=$1 ORDER BY created_at,id', [cid])
    expect(ordered.rows.map(m => m.id)).toEqual(['welcome123456789', prompt, answer, 'prompt2222222222', 'answer2222222222'])
    const unique = await state.db!.query<{ count: number }>('SELECT count(DISTINCT created_at)::int AS count FROM conversation_messages WHERE conversation_id=$1', [cid])
    expect(unique.rows[0].count).toBe(5)
    await moveConversationResponse(cid, answer, 'down')
    expect((await getConversation(cid, 'owner', true)).messages.slice(-2).map(m => m.id)).toEqual([prompt, answer])
  })
  it('can move the first real pair in conversations without an introduction', async () => {
    await state.db!.exec(`DELETE FROM conversation_messages WHERE id IN ('welcome123456789','concurrent123456');
      INSERT INTO conversation_messages (id, conversation_id, role, content, created_at, prompt_message_id) VALUES
      ('prompt2222222222', '${cid}', 'user', 'Second prompt', '2026-01-05', NULL),
      ('answer2222222222', '${cid}', 'assistant', 'Second answer', '2026-01-06', 'prompt2222222222');`)
    expect(await moveConversationResponse(cid, answer, 'down')).toEqual([prompt, answer])
    expect((await getConversation(cid, 'owner', true)).messages.map(m => m.id)).toEqual(['prompt2222222222', 'answer2222222222', prompt, answer])
    expect(await moveConversationResponse(cid, answer, 'up')).toEqual([prompt, answer])
    expect((await getConversation(cid, 'owner', true)).messages.map(m => m.id)).toEqual([prompt, answer, 'prompt2222222222', 'answer2222222222'])
  })
  it('does not reinterpret legacy prompt links after chronology changes and another startup', async () => {
    await state.db!.exec(`INSERT INTO conversation_messages (id, conversation_id, role, content, created_at)
      VALUES ('standalone123456', '${cid}', 'assistant', 'Legacy unlinked answer', '2026-01-05');`)
    await moveConversationResponse(cid, answer, 'down')
    expect((await getConversation(cid, 'owner', true)).messages.map(m => m.id)).toEqual(['welcome123456789', 'concurrent123456', 'standalone123456', prompt, answer])
    await state.db!.exec(MESSAGE_SCHEMA_SQL)
    expect((await getMessageById('standalone123456')).prompt_message_id).toBeNull()
    expect((await getMessageById(answer)).prompt_message_id).toBe(prompt)
  })
  it('renames the legacy column without losing existing flags and remains idempotent', async () => {
    await state.db!.exec(`ALTER TABLE conversation_messages RENAME COLUMN disabled TO deleted;
      UPDATE conversation_messages SET deleted=TRUE WHERE id IN ('${answer}', '${prompt}');`)
    await state.db!.exec(MESSAGE_SCHEMA_SQL)
    await state.db!.exec(MESSAGE_SCHEMA_SQL)
    expect((await getMessageById(answer)).disabled).toBe(true)
    expect((await getMessageById(prompt)).disabled).toBe(true)
    const columns = await state.db!.query<{ column_name: string }>("SELECT column_name FROM information_schema.columns WHERE table_name='conversation_messages'")
    expect(columns.rows.map(row => row.column_name)).toContain('disabled')
    expect(columns.rows.map(row => row.column_name)).not.toContain('deleted')
    const response = await request(app).get(`/conversations/${cid}`).set('x-conversation-token', 'owner-secret')
    expect(response.body.messages.find((message: { id: string }) => message.id === answer)).toMatchObject({ disabled: true })
    expect(response.body.messages.every((message: Record<string, unknown>) => !('deleted' in message))).toBe(true)
    expect(buildChatHistory((await getConversation(cid)).messages).map(m => m.content)).toEqual(['Different concurrent prompt'])
  })
  it('merges flags safely if an interrupted upgrade left both column names', async () => {
    await state.db!.exec(`ALTER TABLE conversation_messages ADD COLUMN deleted BOOLEAN DEFAULT FALSE;
      UPDATE conversation_messages SET deleted=TRUE WHERE id='${prompt}';
      UPDATE conversation_messages SET disabled=TRUE WHERE id='${answer}';`)
    await state.db!.exec(MESSAGE_SCHEMA_SQL)
    expect((await getMessageById(answer)).disabled).toBe(true)
    expect((await getMessageById(prompt)).disabled).toBe(true)
    expect((await request(app).delete(url()).set('x-conversation-token', 'owner-secret')).status).toBe(404)
  })
})
