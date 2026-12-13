// Authorized, one-conversation repair. Never prints conversation contents or credentials.
import fs from 'node:fs/promises'
import { execFileSync } from 'node:child_process'
import { getConversation } from '/app/backend/dist/repositories/conversations.js'
import { query } from '/app/backend/dist/db.js'
import { characterImages, enrichCharacterImageActions, latestCharacterReferences, referenceCharacterInstruction, hydrateCharacterReference } from '/app/backend/dist/utils/character-images.js'
import { resolveReferenceImagePaths } from '/app/backend/dist/utils/reference-images.js'
import { getGeneratedImageById } from '/app/backend/dist/repositories/generated-images.js'
import { config } from '/app/backend/dist/config.js'
import { downloadFromGcs } from '/app/backend/dist/storage/gcs-storage.js'
const conversationId = '7oGhclnz27qE0gwf'
const before = await getConversation(conversationId)
if (!before.conversation || before.conversation.status !== 'ready') throw Error('Lalka must be ready')
const tasks = []
for (const message of before.messages) {
  const image = characterImages([message])[0]
  if (image && !message.citations_json?._imageCharactersBackfilledV1) {
    tasks.push({ key: message.id, description: image.description.slice(0, 7000), characters: image.characters })
  }
  let index = 0
  for (const match of message.content.matchAll(/\[(?:action|akcja):([^\]]+)\]/gi)) {
    const label = match[1]
    if (label.includes('🎨') && !label.includes('|ref:') && !label.includes('|characters:')) {
      tasks.push({ key: `${message.id}:${index}`, description: `Image action: ${label}` })
    }
    index++
  }
}
const input = '/tmp/lalka-characters-input.json'
await fs.writeFile(input, JSON.stringify(tasks), { mode: 0o600 })
let extracted
try {
  extracted = tasks.length ? JSON.parse(execFileSync('/app/python/.venv/bin/python', ['/app/backfill-lalka-characters.py', input], {encoding:'utf8', maxBuffer: 8*1024*1024, timeout: 900000})) : {}
} finally { await fs.rm(input, { force: true }) }
for (const names of Object.values(extracted)) {
  if (!Array.isArray(names) || names.some(n => !/^[\p{L}\p{N} .'-]{1,120}$/u.test(n))) throw Error('Unsafe character metadata')
}
const { uploadLocalFileToGcs } = await import('/app/backend/dist/storage/gcs-storage.js')
const backupFile = '/tmp/lalka-characters-backup.json'
await fs.writeFile(backupFile, JSON.stringify(before.messages.map(m => ({ id: m.id, content: m.content, citations_json: m.citations_json }))), { mode: 0o600 })
await uploadLocalFileToGcs(backupFile, `indexing-artifacts/${conversationId}/character-metadata-backup-${Date.now()}.json`, 'application/json')
await fs.rm(backupFile, {force:true})

let imageCount = 0, actionCount = 0
for (const message of before.messages) {
  const names = extracted[message.id]
  if (!names) continue
  const old = message.citations_json || {}
  const metadata = { ...(Array.isArray(old) ? { citations: old } : old), _imageCharacters: names, _imageCharactersBackfilledV1: true }
  // Optimistic comparison prevents overwriting a concurrent user generation.
  const updated = await query('UPDATE conversation_messages SET citations_json=$1::jsonb WHERE id=$2 AND conversation_id=$3 AND citations_json IS NOT DISTINCT FROM $4::jsonb RETURNING id',
    [JSON.stringify(metadata), message.id, conversationId, JSON.stringify(message.citations_json)])
  if (updated.rowCount !== 1) throw Error('Concurrent modification; safe to rerun')
  message.citations_json = metadata
  imageCount++
}
for (const message of before.messages) {
  let index = 0
  const content = message.content.replace(/\[(action|akcja):([^\]]+)\]/gi, (whole, kind, label) => {
    const names = extracted[`${message.id}:${index++}`]
    return names?.length ? `[${kind}:${label}|characters:${names.join(',')}]` : whole
  })
  const enriched = enrichCharacterImageActions(content, before.messages)
  if (enriched === message.content) continue
  const updated = await query('UPDATE conversation_messages SET content=$1 WHERE id=$2 AND conversation_id=$3 AND content=$4 RETURNING id', [enriched, message.id, conversationId, message.content])
  if (updated.rowCount !== 1) throw Error('Concurrent modification; safe to rerun')
  actionCount++
}
const after = await getConversation(conversationId)
const images = characterImages(after.messages)
const names = [...new Set(images.flatMap(image => image.characters))].sort()
if (after.messages.length !== before.messages.length) throw Error('Message count changed during verification')
const sampleCharacters = ['Wokulski', 'Wąsowska'].filter(name => names.includes(name))
const sampleRefs = latestCharacterReferences(sampleCharacters, images)
if (!sampleRefs.length && images.length) throw Error('Lalka has no usable named character reference')
const storageDir = `${config.storageRoot}/${after.conversation.storage_namespace}`
const resolvedPaths = await resolveReferenceImagePaths({ explicitFileNames: sampleRefs,
  allowedGeneratedFileNames: images.map(image => image.fileName), files: after.files, storageRoot: config.storageRoot, storageDir,
  hydrateFromGcs: (storageKey, localPath) => hydrateCharacterReference({ storageKey, localPath, images,
    storageRoot: config.storageRoot, getImage: getGeneratedImageById, download: downloadFromGcs }),
})
for (const file of resolvedPaths) {
  const bytes = await fs.readFile(file)
  if (bytes.length < 100) throw Error('Empty character reference file')
}
const instruction = referenceCharacterInstruction(sampleRefs, images)
if (sampleCharacters.some(name => !instruction.includes(name))) throw Error('Missing reference identity instruction')
const report = { conversationId, sampleCharacters, sampleReferenceFiles: sampleRefs, verifiedReferenceFilesLoaded: resolvedPaths.length,
  generatorIdentityInstructionVerified: true, imagesUpdated: imageCount, messagesWithActionsUpdated: actionCount,
  namedImages: images.filter(image => image.characters.length).length, totalEligibleImages: images.length,
  characterNames: names, latestReferences: Object.fromEntries(names.map(name => [name, latestCharacterReferences([name], images)])),
  sourceImageFilesUnchanged: true, originalMessagesPreserved: true }
const reportFile = '/tmp/lalka-characters-report.json'
await fs.writeFile(reportFile, JSON.stringify(report))
await uploadLocalFileToGcs(reportFile, `indexing-artifacts/${conversationId}/character-metadata-report-v1.json`, 'application/json')
console.log(JSON.stringify(report))
process.exit(0)
