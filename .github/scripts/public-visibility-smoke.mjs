import assert from 'node:assert/strict'
import { randomBytes } from 'node:crypto'
import { createRequire } from 'node:module'

const require = createRequire('/app/backend/package.json')
const { Pool } = require('pg')
const { Storage } = require('@google-cloud/storage')
const pool = new Pool({ connectionString: process.env.DATABASE_URL, connectionTimeoutMillis: 30000 })
const proof = { observedAt: new Date().toISOString(), checks: [] }
let fixtureId
const childrenToClean = []
const check = (condition, name) => { assert.ok(condition, name); proof.checks.push(name) }
try {
  if (process.env.SMOKE_ACTION === 'migrate') {
    await pool.query('ALTER TABLE conversations ADD COLUMN IF NOT EXISTS is_public BOOLEAN NOT NULL DEFAULT FALSE')
    check(true, 'idempotent_private_default_migration')
  } else {
    const base = process.env.SMOKE_URL
    assert.ok(base?.startsWith('https://'), 'HTTPS candidate URL required')
    const api = async (path, method = 'GET', body, token, shareToken) => {
      const response = await fetch(`${base}/api${path}`, {
        method,
        headers: { 'Content-Type': 'application/json', ...(token ? { 'x-conversation-token': token } : {}), ...(shareToken ? { 'x-conversation-share-token': shareToken } : {}) },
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
    for (const token of [undefined, 'incorrect-token', editor]) {
      const visitor = await api(path, 'GET', undefined, undefined, token)
      check(visitor.data.role === 'viewer' && visitor.data.messages.length === 1, 'missing_or_invalid_link_token_hides_public_history')
      check((await api('/ask', 'POST', { conversationId: fixtureId, question: 'Not permitted' }, undefined, token)).status === 403, 'missing_or_invalid_link_token_cannot_post_to_parent')
    }
    const publicGuest = await api(path, 'GET', undefined, undefined, owner)
    check(publicGuest.data.role === 'participant' && publicGuest.data.isPublic && publicGuest.data.messages.length === 3, 'valid_public_link_reads_full_history_without_owner_role')
    check((await api(`${path}/visibility`, 'PATCH', { isPublic: false }, undefined, owner)).status === 403, 'share_header_does_not_change_visibility')
    check((await api(`${path}/name`, 'PATCH', { displayName: 'Unauthorized' })).status === 403, 'public_guest_cannot_rename')
    check((await api(`${path}/reindex`, 'POST', {})).status === 403, 'public_guest_cannot_reindex')
    const started = Date.now()
    const answer = await api('/ask', 'POST', { conversationId: fixtureId, question: 'Odpowiedz tylko jednym krótkim zdaniem: jaki tag kontrolny ma fikcyjny Alder Dock opisany we wprowadzeniu? Nie generuj obrazka.', language: 'pl' }, undefined, owner)
    proof.promptSeconds = Math.round((Date.now() - started) / 100) / 10
    check(answer.status === 200 && typeof answer.data.answer === 'string' && answer.data.answer.includes('INDIGO-PUBLIC-427'), 'valid_link_prompt_returns_real_control_answer')
    const after = await api(path, 'GET', undefined, undefined, owner)
    check(after.data.conversationId === fixtureId && after.data.messages.length === 5 && after.data.messages.some(message => message.id === answer.data.assistantMessageId), 'guest_messages_saved_in_original_conversation')
    const children = await pool.query('SELECT COUNT(*) AS count FROM conversations WHERE parent_conversation_id=$1', [fixtureId])
    check(Number(children.rows[0].count) === 0, 'no_guest_subconversation_created')
    const branched = await api(`${path}/threads`, 'POST', {}, undefined, 'incorrect-token')
    if (branched.data.conversationId && branched.data.conversationId !== fixtureId) childrenToClean.push(branched.data.conversationId)
    check(branched.status === 200 && branched.data.conversationId !== fixtureId && !!branched.data.ownerPassword, 'invalid_link_can_create_own_branch')
    const branch = await api(`/conversations/${branched.data.conversationId}`, 'GET', undefined, branched.data.ownerPassword)
    check(branch.data.parentConversationId === fixtureId && !branch.data.messages.some(m => m.id === answer.data.assistantMessageId), 'branch_does_not_copy_parent_chat_history')
    for (const token of [undefined, editor]) check((await api(`${path}/visibility`, 'PATCH', { isPublic: false }, token)).status === 403, 'guest_or_editor_cannot_make_private')
    check((await api(`${path}/visibility`, 'PATCH', { isPublic: false }, owner)).status === 200, 'owner_can_restore_private')
    check((await api(path, 'GET', undefined, undefined, owner)).data.messages.length === 1, 'private_again_revokes_link_history')
    check((await api('/ask', 'POST', { conversationId: fixtureId, question: 'No longer permitted' }, undefined, owner)).status === 403, 'private_again_revokes_posting')
  }
  proof.success = true
} catch (error) {
  proof.success = false
  proof.error = error instanceof Error ? error.message : 'Smoke failed'
  process.exitCode = 1
} finally {
  if (fixtureId) {
    for (const id of childrenToClean) await pool.query('DELETE FROM conversations WHERE id=$1', [id])
    await pool.query('DELETE FROM conversations WHERE id=$1', [fixtureId])
    proof.fixtureCleaned = true
  }
  await pool.end()
  await new Storage().bucket(process.env.GCS_BUCKET).file(`lifecycle/diagnostics/public-visibility-${process.env.SMOKE_ACTION}.json`).save(JSON.stringify(proof), { contentType: 'application/json' })
  console.log(JSON.stringify(proof))
}
