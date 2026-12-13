import { describe, it, expect, vi } from 'vitest'
import fs from 'node:fs/promises'
import os from 'node:os'
import path from 'node:path'
import { characterImages, enrichCharacterImageActions, latestCharacterReferences, referenceCharacterInstruction } from '../src/utils/character-images.js'
import { resolveReferenceImagePaths } from '../src/utils/reference-images.js'
import type { ConversationMessageRecord } from '../src/types.js'

function image(file: string, names: string[], description = names.join(', ')): ConversationMessageRecord {
  return { id: file, conversation_id: 'conv', role: 'assistant', user_id: 0,
    content: `![scene](/api/storage/conv/${file})`,
    citations_json: { _generatedImageDescription: description, _imageCharacters: names } }
}
const messages = [image('old.png', ['Wokulski']), image('woman.png', ['Wąsowska']), image('latest.png', ['Wokulski'])]
describe('character image continuity', () => {
  it('uses the latest image per named character, never the three most recent unrelated images', () => {
    expect(latestCharacterReferences(['Wokulski', 'Wąsowska', 'Rzecki'], characterImages(messages)))
      .toEqual(['latest.png', 'woman.png'])
  })
  it('deduplicates a shared picture and leaves first appearances unreferenced', () => {
    const both = characterImages([image('both.png', ['Wokulski', 'Wąsowska'])])
    expect(latestCharacterReferences(['Wokulski', 'Wąsowska'], both)).toEqual(['both.png'])
    expect(enrichCharacterImageActions('[action:Generate image Rzecki|characters:Rzecki]', messages))
      .toBe('[action:Generate image Rzecki]')
  })
  it('replaces character metadata with validated references using the existing variant wire format', () => {
    expect(enrichCharacterImageActions('[action:Wygeneruj obraz 🎨|characters:Wokulski,Wąsowska]', messages))
      .toBe('[action:Wygeneruj obraz 🎨|ref:latest.png,woman.png]')
    expect(enrichCharacterImageActions('[action:Generate next variant 🎨|ref:old.png]', messages))
      .toBe('[action:Generate next variant 🎨|ref:old.png]')
  })
  it('excludes external, cross-conversation and invented references', () => {
    const invalid = image('escape.png', ['Wokulski'])
    invalid.content = '![x](/api/storage/other/escape.png)'
    expect(characterImages([invalid])).toEqual([])
  })
  it('labels input images and tells the actual generator to retain identity but change scene', () => {
    const instruction = referenceCharacterInstruction(['latest.png', 'woman.png'], characterImages(messages))
    expect(instruction).toContain('Reference 1: Wokulski')
    expect(instruction).toContain('Reference 2: Wąsowska')
    expect(instruction).toContain('Preserve their facial identity')
    expect(instruction).toContain('NEW scene')
  })
  it('hydrates variant references on a fresh instance, rejects foreign files and fails on missing GCS references', async () => {
    const root = await fs.mkdtemp(path.join(os.tmpdir(), 'continuity-'))
    try {
      const opts = { files: [], storageRoot: root, storageDir: path.join(root, 'conv'),
        explicitFileNames: ['latest.png'], allowedGeneratedFileNames: ['latest.png'] }
      const hydrate = vi.fn(async (_key: string, target: string) => {
        await fs.mkdir(path.dirname(target), { recursive: true }); await fs.writeFile(target, 'png')
      })
      expect(await resolveReferenceImagePaths({ ...opts, hydrateFromGcs: hydrate })).toEqual([path.join(root, 'conv/latest.png')])
      expect(hydrate).toHaveBeenCalledWith('conv/latest.png', path.join(root, 'conv/latest.png'))
      await expect(resolveReferenceImagePaths({ ...opts, explicitFileNames: ['foreign.png'] })).rejects.toThrow('Unknown reference')
      await fs.unlink(path.join(root, 'conv/latest.png'))
      await expect(resolveReferenceImagePaths({ ...opts, hydrateFromGcs: async () => { throw Error('GCS missing') } })).rejects.toThrow('GCS missing')
    } finally { await fs.rm(root, { recursive: true, force: true }) }
  })
})

it('accepts reused references only with persisted provenance and verifies the registry before hydration', async () => {
  const { hydrateCharacterReference } = await import('../src/utils/character-images.js')
  const msg = image('original.png', ['Wokulski'])
  msg.content = '![x](/api/storage/source/original.png)'
  msg.citations_json._reusedImage = { sourceConversationId: 'source', sourceImageId: '11111111-1111-4111-8111-111111111111' }
  const images = characterImages([msg])
  expect(images).toHaveLength(1)
  const download = vi.fn(async () => {})
  const options = { storageKey: `conv/${images[0].fileName}`, localPath: '/tmp/ref.png', storageRoot: '/nonexistent-root', images, download }
  await expect(hydrateCharacterReference({ ...options, getImage: async () => null })).rejects.toThrow('Unverified reused')
  expect(download).not.toHaveBeenCalled()
  await hydrateCharacterReference({ ...options, getImage: async () => ({ conversation_id: 'source', storage_namespace: 'source-ns', file_name: 'original.png' }) })
  expect(download).toHaveBeenCalledWith('source-ns/original.png', '/tmp/ref.png')
})
