import assert from 'node:assert/strict'
import { randomBytes } from 'node:crypto'
import { createRequire } from 'node:module'

const require = createRequire('/app/backend/package.json')
const { Pool } = require('pg')
const { Storage } = require('@google-cloud/storage')
const pool = new Pool({ connectionString: process.env.DATABASE_URL, connectionTimeoutMillis: 30000 })
const proof = { observedAt: new Date().toISOString(), checks: [] }
let fixtureId
const check = (condition, name) => { assert.ok(condition, name); proof.checks.push(name) }
try {
  if (process.env.SMOKE_ACTION === 'migrate') {
    await pool.query('ALTER TABLE conversations ADD COLUMN IF NOT EXISTS is_public BOOLEAN NOT NULL DEFAULT FALSE')
    check(true, 'idempotent_private_default_migration')
  } else {
    const base = process.env.SMOKE_URL
    assert.ok(base?.startsWith('https://'), 'HTTPS candidate URL required')
    const api = async (path, method = 'GET', body, token) => {
      const response = await fetch(`${base}/api${path}`, {
        method,
        headers: { 'Content-Type': 'application/json', ...(token ? { 'x-conversation-token': token } : {}) },
        body: body === undefined ? undefined : JSON.stringify(body),
        signal: AbortSignal.timeout(240000),
      })
      const text = await response.text()
      let data
      try { data = JSON.parse(text) } catch { data = {} }
      return { status: response.status, data, cacheControl: response.headers.get('cache-control') }
    }
    const created = await api('/conversations', 'POST', {})
    check(created.status === 200 && typeof created.data.ownerPassword === 'string', 'synthetic_fixture_created')
    fixtureId = created.data.conversationId
    assert.match(fixtureId, /^[A-Za-z0-9_-]+$/)
    const owner = created.data.ownerPassword
    const editor = randomBytes(24).toString('hex')
    await pool.query('INSERT INTO conversation_access_tokens (token,conversation_id,role) VALUES ($1,$2,$3)', [editor, fixtureId, 'editor'])
    for (const [index, role, content] of [[0, 'assistant', 'Synthetic document introduction: Alder Dock control tag INDIGO-PUBLIC-427.'], [1, 'user', 'Synthetic private question.'], [2, 'assistant', 'Synthetic private answer.']]) {
      await pool.query('INSERT INTO conversation_messages (id,conversation_id,role,content,created_at) VALUES ($1,$2,$3,$4,NOW()+$5*INTERVAL \'1 millisecond\')', [randomBytes(8).toString('hex'), fixtureId, role, content, index])
    }
    const path = `/conversations/${fixtureId}`
    const guest = await api(path)
    check(guest.data.isPublic === false && guest.data.messages.length === 1, 'default_private_hides_history')
    check(guest.cacheControl === 'private, no-store', 'private_response_not_cached')
    check((await api(path, 'GET', undefined, owner)).data.messages.length === 3, 'owner_reads_full_history')
    for (const token of [undefined, 'incorrect-token', editor]) {
      check((await api(`${path}/visibility`, 'PATCH', { isPublic: true }, token)).status === 403, 'guest_or_editor_cannot_publish')
    }
    check((await api('/ask', 'POST', { conversationId: fixtureId, question: 'Not permitted' })).status === 403, 'private_guest_cannot_post')
    check((await api(`${path}/visibility`, 'PATCH', { isPublic: true }, owner)).status === 200, 'owner_can_publish')
    const publicGuest = await api(path)
    check(publicGuest.data.role === 'viewer' && publicGuest.data.isPublic && publicGuest.data.messages.length === 3, 'public_guest_reads_full_history_without_owner_role')
    check((await api(`${path}/name`, 'PATCH', { displayName: 'Unauthorized' })).status === 403, 'public_guest_cannot_rename')
    check((await api(`${path}/reindex`, 'POST', {})).status === 403, 'public_guest_cannot_reindex')
    const started = Date.now()
    const answer = await api('/ask', 'POST', { conversationId: fixtureId, question: 'Odpowiedz tylko jednym krótkim zdaniem: jaki tag kontrolny ma fikcyjny Alder Dock opisany we wprowadzeniu? Nie generuj obrazka.', language: 'pl' })
    proof.promptSeconds = Math.round((Date.now() - started) / 100) / 10
    check(answer.status === 200 && typeof answer.data.answer === 'string' && answer.data.answer.includes('INDIGO-PUBLIC-427'), 'tokenless_public_prompt_returns_real_control_answer')
    const after = await api(path)
    check(after.data.conversationId === fixtureId && after.data.messages.length === 5 && after.data.messages.some(message => message.id === answer.data.assistantMessageId), 'guest_messages_saved_in_original_conversation')
    const children = await pool.query('SELECT COUNT(*) AS count FROM conversations WHERE parent_conversation_id=$1', [fixtureId])
    check(Number(children.rows[0].count) === 0, 'no_guest_subconversation_created')
    for (const token of [undefined, editor]) check((await api(`${path}/visibility`, 'PATCH', { isPublic: false }, token)).status === 403, 'guest_or_editor_cannot_make_private')
    check((await api(`${path}/visibility`, 'PATCH', { isPublic: false }, owner)).status === 200, 'owner_can_restore_private')
    check((await api(path)).data.messages.length === 1, 'private_again_hides_history')
    check((await api('/ask', 'POST', { conversationId: fixtureId, question: 'No longer permitted' })).status === 403, 'private_again_revokes_posting')
  }
  proof.success = true
} catch (error) {
  proof.success = false
  proof.error = error instanceof Error ? error.message : 'Smoke failed'
  process.exitCode = 1
} finally {
  if (fixtureId) {
    await pool.query('DELETE FROM conversations WHERE id=$1', [fixtureId])
    proof.fixtureCleaned = true
  }
  await pool.end()
  await new Storage().bucket(process.env.GCS_BUCKET).file(`lifecycle/diagnostics/public-visibility-${process.env.SMOKE_ACTION}.json`).save(JSON.stringify(proof), { contentType: 'application/json' })
  console.log(JSON.stringify(proof))
}
