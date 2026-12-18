import { PGlite } from '@electric-sql/pglite'
import request from 'supertest'
import Koa from 'koa'
import bodyParser from 'koa-bodyparser'
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { MESSAGE_SCHEMA_SQL } from '../src/message-schema.js'

const state = vi.hoisted(() => ({ db: null as PGlite | null }))
vi.mock('../src/db.js', () => ({ query: (sql: string, values: unknown[] = []) => state.db!.query(sql, values) }))
import { conversationsRouter } from '../src/routes/conversations.js'
import { deleteConversationResponse, getConversation, getMessageById, insertConversationMessage } from '../src/repositories/conversations.js'
import { buildChatHistory, getWelcomeMessages } from '../src/utils/chat-history.js'
import { visibleConversationMessages } from '../src/utils/conversation-access.js'

const cid = 'conversation1234'
const prompt = 'prompt1234567890'
const answer = 'answer1234567890'
const app = new Koa().use(bodyParser()).use(conversationsRouter.routes()).callback()
const url = (id = answer) => `/conversations/${cid}/messages/${id}`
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
describe('soft deletion of model responses', () => {
  it('atomically flags the linked pair, excludes it from conversation/history and preserves /m/ access', async () => {
    const response = await request(app).delete(url()).set('x-conversation-token', 'owner-secret')
    expect(response.status).toBe(200)
    expect(response.body.deletedIds.sort()).toEqual([answer, prompt].sort())
    const stored = await getMessageById(answer)
    expect(stored.deleted).toBe(true)
    const direct = await request(app).get(`/messages/${answer}`)
    expect(direct.status).toBe(200)
    expect(direct.body.content).toBe('Response')
    const conversation = await getConversation(cid)
    expect(conversation.messages.map(m => m.id)).toEqual(['welcome123456789', 'concurrent123456'])
    expect(buildChatHistory(conversation.messages).map(m => m.content)).toEqual(['Different concurrent prompt'])
    expect(buildChatHistory([stored])).toEqual([])
    expect(getWelcomeMessages([{ ...stored, citations_json: { _uploadedFileNames: ['book.pdf'] } }])).toEqual([])
    expect((await request(app).delete(url()).set('x-conversation-token', 'owner-secret')).status).toBe(200)
  })
  it('rejects unauthorized, wrong-conversation, user and internal targets', async () => {
    expect((await request(app).delete(url())).status).toBe(403)
    expect((await request(app).delete(url()).set('x-conversation-token', 'wrong')).status).toBe(403)
    expect((await request(app).delete(url(prompt)).set('x-conversation-token', 'owner-secret')).status).toBe(404)
    await state.db!.query('UPDATE conversation_messages SET conversation_id=$1 WHERE id=$2', ['anotherconv12345', answer])
    expect(await deleteConversationResponse(cid, answer)).toEqual([])
    await state.db!.query('UPDATE conversation_messages SET conversation_id=$1,is_internal=TRUE WHERE id=$2', [cid, answer])
    expect(await deleteConversationResponse(cid, answer)).toEqual([])
    expect((await request(app).get(`/messages/${answer}`)).status).toBe(404)
    expect((await getMessageById(prompt)).deleted).toBe(false)
  })
  it('allows editors and valid public participants but rejects revoked sharing', async () => {
    expect((await request(app).delete(url()).set('x-conversation-token', 'editor-secret')).status).toBe(200)
    await state.db!.query('UPDATE conversations SET is_public=TRUE WHERE id=$1', [cid])
    expect((await request(app).delete(url()).set('x-conversation-share-token', 'owner-secret')).status).toBe(200)
    await state.db!.query('UPDATE conversations SET is_public=FALSE WHERE id=$1', [cid])
    expect((await request(app).delete(url()).set('x-conversation-share-token', 'owner-secret')).status).toBe(403)
  })
  it('backfills legacy adjacent turns idempotently and does not expose a response after deleting the introduction', async () => {
    await state.db!.query("DELETE FROM conversation_messages WHERE id='concurrent123456'")
    await state.db!.query('UPDATE conversation_messages SET prompt_message_id=NULL WHERE id=$1', [answer])
    await state.db!.exec(MESSAGE_SCHEMA_SQL)
    await state.db!.exec(MESSAGE_SCHEMA_SQL)
    expect((await getMessageById(answer)).prompt_message_id).toBe(prompt)
    await deleteConversationResponse(cid, 'welcome123456789')
    const conversation = await getConversation(cid)
    expect(visibleConversationMessages(conversation.conversation!, conversation.messages, 'viewer')).toEqual([])
    expect(await deleteConversationResponse(cid, answer)).toContain(prompt)
  })
  it('does not guess a legacy prompt when concurrent questions make the relation ambiguous', async () => {
    await state.db!.query('UPDATE conversation_messages SET prompt_message_id=NULL WHERE id=$1', [answer])
    await state.db!.exec(MESSAGE_SCHEMA_SQL)
    expect((await getMessageById(answer)).prompt_message_id).toBeNull()
    await deleteConversationResponse(cid, 'welcome123456789')
    const conversation = await getConversation(cid)
    expect(visibleConversationMessages(conversation.conversation!, conversation.messages, 'viewer')).toEqual([])
    expect(await deleteConversationResponse(cid, answer)).toEqual([answer])
    expect((await getMessageById(prompt)).deleted).toBe(false)
    expect((await getMessageById('concurrent123456')).deleted).toBe(false)
  })
  it('stores the exact prompt relation on new responses, regardless of completion order', async () => {
    const id = await insertConversationMessage({ conversationId: cid, role: 'assistant', content: 'New response', promptMessageId: prompt })
    expect((await getMessageById(id)).prompt_message_id).toBe(prompt)
    expect(await deleteConversationResponse(cid, id)).toContain(prompt)
    expect((await getMessageById('concurrent123456')).deleted).toBe(false)
  })
})
