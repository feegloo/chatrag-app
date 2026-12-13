import fs from 'node:fs/promises'
import path from 'node:path'
import type { ConversationMessageRecord } from '../types.js'

export type CharacterImage = { fileName: string; characters: string[]; description: string; sourceImageId?: string; sourceConversationId?: string; sourceFileName?: string }
const safeFile = /^[a-zA-Z0-9_-]+\.(?:png|jpe?g|webp)$/i
const normalize = (s: string) => s.normalize('NFKC').toLocaleLowerCase('pl').trim()

/** Only original, generated images in this conversation are eligible references. */
export function characterImages(messages: ConversationMessageRecord[]): CharacterImage[] {
  return messages.filter(m => m.role === 'assistant').flatMap(m => {
    const description = m.citations_json?._generatedImageDescription
    if (typeof description !== 'string') return []
    const match = [...m.content.matchAll(/!\[[^\]]*\]\(\/api\/storage\/([^/]+)\/([^/)]+)\)/g)].at(-1)
    if (!match || !safeFile.test(match[2])) return []
    const reused = m.citations_json?._reusedImage
    const crossConversation = match[1] !== m.conversation_id
    if (crossConversation && (reused?.sourceConversationId !== match[1] || !/^[a-f0-9-]{36}$/i.test(reused?.sourceImageId || ''))) return []
    const names = m.citations_json?._imageCharacters
    return [{ fileName: crossConversation && reused ? `character-ref-${reused.sourceImageId}-${match[2]}` : match[2], description,
      ...(crossConversation && reused ? { sourceImageId: reused.sourceImageId, sourceConversationId: match[1], sourceFileName: match[2] } : {}),
      characters: Array.isArray(names) ? names.filter((n): n is string => typeof n === 'string') : [] }]
  })
}

export function latestCharacterReferences(names: string[], images: CharacterImage[]): string[] {
  const refs = names.map(name => [...images].reverse().find(image => {
    if (image.characters.length) return image.characters.some(n => normalize(n) === normalize(name))
    // Legacy images have descriptions, but no structured character names yet.
    const words = normalize(image.description).match(/[\p{L}\p{N}]+/gu) || []
    const needle = normalize(name).match(/[\p{L}\p{N}]+/gu) || []
    return needle.length > 0 && words.some((_, i) => needle.every((w, j) => words[i + j] === w))
  })?.fileName).filter((n): n is string => Boolean(n))
  // The image API currently supports four input images. Never silently omit a character.
  const unique = [...new Set(refs)]
  if (unique.length > 4) throw new Error('At most four distinct character reference images are supported')
  return unique
}

/** Resolve model-proposed character metadata to real, latest in-conversation identifiers. */
export function enrichCharacterImageActions(answer: string, messages: ConversationMessageRecord[]): string {
  const images = characterImages(messages)
  return answer.replace(/\[(action|akcja):([^\]]+)\]/gi, (_, kind, raw: string) => {
    const [label, ...metadata] = raw.split('|')
    const characters = metadata.find(part => part.startsWith('characters:'))?.slice(11)
    if (characters === undefined) return `[${kind}:${raw}]`
    const refs = latestCharacterReferences(characters.split(',').map(n => n.trim()).filter(Boolean), images)
    return `[${kind}:${label.trim()}${refs.length ? `|ref:${refs.join(',')}` : ''}]`
  })
}

export function referenceCharacterInstruction(refs: string[], images: CharacterImage[]): string {
  if (!refs.length) return ''
  return 'VISUAL CONTINUITY: The attached reference images show the current appearance of these characters. '
    + 'Preserve their facial identity, hair, age and distinctive features. Use the requested NEW scene, pose and clothing; '
    + 'do not copy the old composition. Do not transfer one character\'s face to another.\n'
    + refs.map((file, i) => {
      const image = images.find(item => item.fileName === file)
      return `Reference ${i + 1}: ${image?.characters.join(', ') || 'characters identified in description'}; ${image?.description || ''}`
    }).join('\n')
}


export function referencesForQuestion(question: string, images: CharacterImage[]): string[] {
  const words = normalize(question).match(/[\p{L}\p{N}]+/gu) || []
  const names = [...new Set(images.flatMap(image => image.characters))].filter(name => {
    const parts = normalize(name).match(/[\p{L}\p{N}]+/gu) || []
    return parts.length && words.some((_, i) => parts.every((word, j) => words[i + j] === word))
  })
  return latestCharacterReferences(names, images)
}


/** A reused image must match its trusted DB registry before copying into this namespace. */
export async function hydrateCharacterReference(options: {
  storageKey: string; localPath: string; images: CharacterImage[]; storageRoot: string
  getImage: (id: string) => Promise<{ conversation_id: string; storage_namespace: string; file_name: string } | null>
  download?: (key: string, localPath: string) => Promise<unknown>
}): Promise<void> {
  const image = options.images.find(image => image.fileName === path.basename(options.storageKey))
  let key = options.storageKey
  if (image?.sourceImageId) {
    const record = await options.getImage(image.sourceImageId)
    if (!record || record.conversation_id !== image.sourceConversationId || record.file_name !== image.sourceFileName || !/^[A-Za-z0-9_-]+$/.test(record.storage_namespace)) {
      throw new Error('Unverified reused character image')
    }
    key = `${record.storage_namespace}/${record.file_name}`
    const sourcePath = path.join(options.storageRoot, key)
    try {
      await fs.mkdir(path.dirname(options.localPath), { recursive: true })
      await fs.copyFile(sourcePath, options.localPath)
      return
    } catch { /* On Cloud Run the original usually lives in GCS. */ }
  }
  if (!options.download) throw new Error('Reference image is unavailable')
  await options.download(key, options.localPath)
}
