// Read-only production check. Invoke the full chain using a fake LLM, without a paid request.
import fs from 'node:fs/promises'
import { execFileSync } from 'node:child_process'
import { getConversation, getInternalWikiMessage } from '/app/backend/dist/repositories/conversations.js'
import { getGeneratedImageById } from '/app/backend/dist/repositories/generated-images.js'
import { config } from '/app/backend/dist/config.js'
import { buildChatHistory } from '/app/backend/dist/utils/chat-history.js'
import { pickConversationImages, resolveConversationImagePaths } from '/app/backend/dist/utils/conversation-images.js'
import { downloadFromGcs, uploadLocalFileToGcs } from '/app/backend/dist/storage/gcs-storage.js'
const conversationId = '7oGhclnz27qE0gwf'
const data = await getConversation(conversationId)
if (!data.conversation) throw Error('Lalka conversation not found')
const wiki = await getInternalWikiMessage(conversationId)
if (!wiki?.trim()) throw Error('Lalka has no internal wiki; verification failed')
const namespace = data.conversation.storage_namespace
const imageKeys = pickConversationImages({ conversationId, storageNamespace: namespace, messages: data.messages, files: data.files })
const paths = await resolveConversationImagePaths({ storageKeys: imageKeys, storageRoot: config.storageRoot, storageNamespace: namespace, hydrateFromGcs: downloadFromGcs, resolveReusedImage: getGeneratedImageById })
if (paths.length !== 3) throw Error(`Expected three recent Lalka images, got ${paths.length}`)
const payload = '/tmp/chatrag-context-input.json'
await fs.writeFile(payload, JSON.stringify({ wiki, paths, storage_dir: `${config.storageRoot}/${namespace}`, history: buildChatHistory(data.messages) }), { mode: 0o600 })
try {
  const report = execFileSync('/app/python/.venv/bin/python', ['/app/verify-answer-context.py', payload], { encoding: 'utf8' })
  const reportPath = '/tmp/chatrag-context-report.json'
  await fs.writeFile(reportPath, report)
  await uploadLocalFileToGcs(reportPath, `indexing-artifacts/${conversationId}/model-context-verification-v1.json`, 'application/json')
  console.log(report)
} finally { await fs.rm(payload, { force: true }) }
process.exit(0)
