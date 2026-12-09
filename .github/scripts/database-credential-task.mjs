import { createRequire } from 'node:module'
const require = createRequire('/app/backend/package.json')
const { Client } = require('pg')
const { Storage } = require('@google-cloud/storage')
const storage = new Storage()
const action = process.env.ROTATION_ACTION
const oldUrl = process.env.OLD_DATABASE_URL
const newUrl = process.env.NEW_DATABASE_URL
const project = process.env.GCP_PROJECT_ID
const instance = 'chatrag-db-instance'
const oldParsed = new URL(oldUrl)
const newParsed = new URL(newUrl)
const username = decodeURIComponent(newParsed.username)
const proof = { action, observedAt: new Date().toISOString(), passwordChanged: false, success: false }
const pause = ms => new Promise(resolve => setTimeout(resolve, ms))
const writeProof = async () => storage.bucket(process.env.GCS_BUCKET).file(`lifecycle/diagnostics/database-rotation-${process.env.ROTATION_RUN_ID}-${action}.json`).save(JSON.stringify(proof), { contentType: 'application/json' })
const apiRoot = `https://sqladmin.googleapis.com/sql/v1beta4/projects/${encodeURIComponent(project)}`
async function api(path, method = 'GET', body) {
  const token = await storage.authClient.getAccessToken()
  const response = await fetch(apiRoot + path, { method, headers: { Authorization: `Bearer ${token}`, ...(body ? { 'Content-Type': 'application/json' } : {}) }, ...(body ? { body: JSON.stringify(body) } : {}), signal: AbortSignal.timeout(30000) })
  if (!response.ok) throw Object.assign(new Error('Cloud SQL administrative request failed'), { code: `SQL_API_${response.status}` })
  return response.json()
}
async function connect(url) {
  const client = new Client({ connectionString: url, connectionTimeoutMillis: 20000, statement_timeout: 15000 })
  try { await client.connect(); return client } catch (error) { await client.end().catch(() => {}); throw error }
}
async function verifyConnection(url) {
  const client = await connect(url)
  try {
    const result = await client.query('SELECT current_user AS username, current_database() AS database, 1 AS control')
    if (result.rows[0].username !== username || result.rows[0].database !== decodeURIComponent(newParsed.pathname.slice(1))) throw Object.assign(new Error('Unexpected database target'), { code: 'TARGET_MISMATCH' })
  } finally { await client.end() }
}
async function verifyOldRejected() {
  try {
    const client = await connect(oldUrl)
    await client.end()
  } catch (error) {
    if (error.code === '28P01') return
    throw error
  }
  throw Object.assign(new Error('Previous database password still accepted'), { code: 'OLD_PASSWORD_ACCEPTED' })
}
async function changePassword(password) {
  let operation
  for (let attempt = 0; attempt < 30; attempt++) {
    try {
      operation = await api(`/instances/${instance}/users?name=${encodeURIComponent(username)}`, 'PUT', { name: username, password })
      break
    } catch (error) { if (error.code !== 'SQL_API_409') throw error; await pause(5000) }
  }
  if (!operation) throw Object.assign(new Error('Concurrent Cloud SQL operation'), { code: 'SQL_OPERATION_BUSY' })
  const deadline = Date.now() + 300000
  while (operation.status !== 'DONE' && Date.now() < deadline) {
    await pause(3000)
    operation = await api(`/operations/${encodeURIComponent(operation.name)}`)
  }
  if (operation.status !== 'DONE' || operation.error?.errors?.length) throw Object.assign(new Error('Password operation did not succeed'), { code: 'PASSWORD_OPERATION_FAILED' })
  proof.operationId = operation.name
}
try {
  if (!['precheck', 'rotate', 'verify', 'rollback'].includes(action)) throw Object.assign(new Error('Invalid action'), { code: 'INVALID_ACTION' })
  if (oldParsed.hostname !== newParsed.hostname || oldParsed.pathname !== newParsed.pathname || oldParsed.username !== newParsed.username || oldParsed.password === newParsed.password) throw Object.assign(new Error('Invalid credential replacement'), { code: 'TARGET_MISMATCH' })
  const state = await api(`/instances/${instance}`)
  if (!state.ipAddresses?.some(ip => ip.type === 'PRIVATE' && ip.ipAddress === newParsed.hostname)) throw Object.assign(new Error('Instance IP mismatch'), { code: 'INSTANCE_MISMATCH' })
  proof.activationPolicy = state.settings?.activationPolicy
  if (action === 'precheck') {
    const users = await api(`/instances/${instance}/users`)
    if (!users.items?.some(user => user.name === username)) throw Object.assign(new Error('Database user not found'), { code: 'USER_NOT_FOUND' })
    await verifyConnection(oldUrl)
    proof.previousConnectionVerified = true
  } else if (action === 'rollback') {
    await changePassword(decodeURIComponent(oldParsed.password))
    await verifyConnection(oldUrl)
    proof.rollbackVerified = true
  } else {
    if (action === 'rotate') {
      proof.rotationStarted = true
      await writeProof()
      await changePassword(decodeURIComponent(newParsed.password))
      proof.passwordChanged = true
      await writeProof()
    }
    await verifyConnection(newUrl)
    proof.newConnectionVerified = true
    await verifyOldRejected()
    proof.oldPasswordRejected = true
  }
  proof.success = true
} catch (error) {
  proof.errorCode = typeof error.code === 'string' ? error.code : 'CREDENTIAL_TASK_FAILED'
  if (action === 'rotate' && proof.rotationStarted) {
    try {
      await changePassword(decodeURIComponent(oldParsed.password))
      await verifyConnection(oldUrl)
      proof.automaticRollbackVerified = true
      proof.passwordChanged = false
    } catch { proof.automaticRollbackVerified = false }
  }
  process.exitCode = 1
} finally {
  await writeProof()
  console.log(JSON.stringify(proof))
}
