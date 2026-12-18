import type { Citation } from '../types.js'
import { canPostToConversation } from '../utils/conversation-access.js'
import Router from '@koa/router'
import path from 'node:path'
import { z } from 'zod'
import * as Sentry from '@sentry/node'
import {
  getConversation,
  getInternalWikiMessage,
  insertConversationMessage,
  resolveConversationRole,
  appendToMessageContent,
} from '../repositories/conversations.js'
import {
  getUserWiki,
  isUserWikiStale,
  upsertUserWiki,
  getConversationWikisForUser,
} from '../repositories/user-wikis.js'
import { buildUserWikiViaApi } from '../python/user-wiki.js'
import { answerQuestion } from '../python/answering.js'
import { generateImage } from '../python/image-gen.js'
import { ensureCollectionIndexed } from '../python/reindex.js'
import { resolveReferenceImagePaths } from '../utils/reference-images.js'
import { enrichCharacterImageActions, characterImages, referencesForQuestion, referenceCharacterInstruction, hydrateCharacterReference } from '../utils/character-images.js'
import { buildChatHistory, getWelcomeMessages } from '../utils/chat-history.js'
import { config } from '../config.js'
import { getConversationToken } from '../utils/request.js'
import { IMAGE_EXTENSIONS, SHORT_ID_RE } from '../constants.js'
import logger from '../logger.js'
import {
  shouldAutoGenerateImage,
  shouldReuseImage,
  isEligibleForImageAugmentation,
  buildAutoImageQuestion,
  renderAutoImageMarkdown,
  renderReusedImageMarkdown,
  mergeCitationsWithImage,
  mergeCitationsWithReusedImage,
} from '../utils/inspired-image.js'
import { findReusableImage, registerReusableImage } from '../python/reusable-image.js'
import { insertGeneratedImage, getGeneratedImageById } from '../repositories/generated-images.js'
import { restoreIndexingArtifacts, uploadLocalFileToGcs, downloadFromGcs } from '../storage/gcs-storage.js'
import { getRequestId, startHeartbeat } from '../middleware/requestId.js'
import { resolveConversationLanguage } from '../utils/conversation-language.js'
import { promptFiles, publicOrigin } from '../utils/file-urls.js'

const askSchema = z.object({
  conversationId: z.string().regex(SHORT_ID_RE),
  question: z.string().min(1),
  userId: z.number().int().nonnegative().optional(),
  language: z.string().trim().min(2).max(16).optional(),
})

export const askRouter = new Router()

askRouter.post('/ask', async (ctx) => {
  const parsed = askSchema.safeParse(ctx.request.body)
  if (!parsed.success) {
    ctx.status = 400
    ctx.body = { error: 'Invalid request' }
    return
  }

  const { conversationId, question, userId: bodyUserId, language } = parsed.data
  const conversationLanguage = resolveConversationLanguage(language)

  // Owners/editors and valid public link holders can post questions
  const token = getConversationToken(ctx)
  const role = await resolveConversationRole(conversationId, token, ctx.get('x-conversation-share-token'))
  const data = await getConversation(conversationId)
  if (!canPostToConversation(role, data.conversation)) {
    ctx.status = 403
    ctx.body = { error: 'A valid conversation or public link token is required' }
    return
  }

  const userId = bodyUserId ?? 0

  if (!data.conversation) {
    ctx.status = 404
    ctx.body = { error: 'Conversation not found' }
    return
  }

  if (data.conversation.status !== 'ready') {
    // Allow questions once the welcome message exists (indexing still in progress).
    // The RAG answers with whatever chunks are available at that point.
    const hasWelcome = data.messages.some((m: { role: string }) => m.role === 'assistant')
    if (!hasWelcome) {
      ctx.status = 409
      ctx.body = { error: 'Conversation is not ready yet', status: data.conversation.status }
      return
    }
  }

  const userMsgId = await insertConversationMessage({
    conversationId,
    role: 'user',
    content: question,
    userId: userId || 0,
  })

  // Reuse a preserved vector collection before requesting an index refresh.
  // Skip when the conversation is still being indexed — otherwise we dispatch a second
  // concurrent full-indexing pass (esp. costly for large PDFs in cloud OCR mode), which
  // blocks the /ask response past the client 120s and Cloud Run 300s timeouts.
  // During 'processing' we answer with the chunks already stored in PostgreSQL.
  if (data.conversation.status === 'ready') {
    await ensureCollectionIndexed(
      conversationId,
      data.conversation.vector_collection_name,
      data.conversation.storage_namespace,
    )
  }

  const chatHistory = buildChatHistory(data.messages)
  // For threads, use parent's welcome messages (file descriptions) as context;
  // for normal conversations, extract from the conversation's own messages.
  const welcomeMessages = data.parentWelcomeContents.length
    ? data.parentWelcomeContents
    : getWelcomeMessages(data.messages)

  // Resolve image file paths and metadata for Vision API (used on "recognize person name")
  const imageFilePaths = data.files
    .filter((f) => IMAGE_EXTENSIONS.has(path.extname(f.original_name).toLowerCase()))
    .map((f) => path.join(config.storageRoot, f.storage_key))
  const fileMetadata: Record<string, unknown> = {}
  for (const f of data.files) {
    if (f.metadata_json) fileMetadata[f.original_name] = f.metadata_json
  }
  // Exact public links for the prompt: built from original names, which is what
  // /api/storage resolves (the hashed stored name returns 404 there).
  const uploadedFiles = promptFiles(data.files, conversationId, publicOrigin(ctx.request))

  logger.info(
    { conversationId, questionLen: question.length, imageFiles: imageFilePaths.length, metadataKeys: Object.keys(fileMetadata) },
    'ask request',
  )
  if (imageFilePaths.length) {
    logger.debug({ imageFilePaths }, 'ask image file paths')
  }

  Sentry.logger.info(Sentry.logger.fmt`Ask request for conversation ${conversationId}`, {
    conversation_id: conversationId,
    question_length: question.length,
    image_file_count: imageFilePaths.length,
    metadata_keys: Object.keys(fileMetadata).join(',') || 'none',
    collection_name: data.conversation.vector_collection_name,
  })

  const storageDir = path.join(config.storageRoot, data.conversation.storage_namespace)
  await restoreIndexingArtifacts(data.conversation.storage_namespace, storageDir).catch((error) => {
    console.warn('[indexing] Could not restore stored document context', error)
  })

  // Internal "idea file" — generated once at indexing time. Threads inherit
  // their parent's wiki via storage_namespace fallback inside the repo helper.
  const wikiMessage = await getInternalWikiMessage(conversationId)
  logger.info({ conversationId, wikiPresent: Boolean(wikiMessage) }, 'answer context prepared')

  // Cross-conversation master wiki (Section 3b) — injected when the feature
  // flag is enabled and the user has an existing master wiki stored in DB.
  let userWikiMessage: string | undefined
  if (config.userWikiEnabled && userId && userId > 0) {
    const stored = await getUserWiki(userId)
    if (stored) userWikiMessage = stored
  }

  // Collect all previously shown suggested questions:
  // 1. Indexing-time suggested questions from DB
  const previousSuggestedQuestions: string[] = data.suggestedQuestions.map((q) => q.question)
  // 2. Action buttons extracted from previous assistant messages ([action:Label])
  const actionRegex = /\[action:\s*([^\]]+)\]/g
  for (const msg of data.messages) {
    if (msg.role === 'assistant' && msg.content) {
      let match
      while ((match = actionRegex.exec(msg.content)) !== null) {
        previousSuggestedQuestions.push(match[1].trim())
      }
      actionRegex.lastIndex = 0
    }
  }

  // Build global citation map from all previous assistant messages so the
  // Python side can assign consistent numbers across turns (same source keeps
  // its number, new sources continue from the highest assigned so far).
  const previousCitations: { chunkId: string; globalNumber: number }[] = []
  {
    const seenChunkIds = new Set<string>()
    for (const msg of data.messages) {
      if (msg.role !== 'assistant') continue
      const raw = msg.citations_json
      // Skip welcome/upload messages
      if (raw && !Array.isArray(raw) && raw._uploadedFileNames) continue
      const citationsArray: Citation[] = Array.isArray(raw)
        ? raw
        : Array.isArray(raw?.citations)
          ? raw.citations
          : []
      citationsArray.forEach((c, i) => {
        if (!c?.chunkId) return
        if (seenChunkIds.has(c.chunkId)) return
        seenChunkIds.add(c.chunkId)
        // citationNumber is set by the renumber post-processing for new messages;
        // fall back to array index + 1 for messages stored before this feature.
        const globalNumber: number = typeof c.citationNumber === 'number' ? c.citationNumber : i + 1
        previousCitations.push({ chunkId: c.chunkId, globalNumber })
      })
    }
  }

  const requestId = getRequestId(ctx)
  const stopHeartbeat = startHeartbeat('python.answer', { conversationId, requestId })
  let result
  try {
    result = await Sentry.startSpan(
      {
        op: 'python.answer',
        name: 'POST /answer',
        attributes: { conversation_id: conversationId, request_id: requestId },
      },
      () =>
        answerQuestion({
          conversationId,
          collectionName: data.conversation.vector_collection_name,
          question,
          chatHistory,
          welcomeMessages,
          imageFilePaths: imageFilePaths.length ? imageFilePaths : undefined,
          fileMetadata: Object.keys(fileMetadata).length ? fileMetadata : undefined,
          uploadedFiles: uploadedFiles.length ? uploadedFiles : undefined,
          storageDir,
          previousSuggestedQuestions: previousSuggestedQuestions.length
            ? previousSuggestedQuestions
            : undefined,
          conversationName: data.conversation.display_name || undefined,
          conversationLanguageCode: conversationLanguage.code || undefined,
          conversationLanguageName: conversationLanguage.nativeName || undefined,
          wikiMessage: wikiMessage || undefined,
          userWikiMessage: userWikiMessage || undefined,
          previousCitations: previousCitations.length ? previousCitations : undefined,
          requestId: requestId || undefined,
        }),
    )
  } finally {
    stopHeartbeat()
  }

  const payload = result.parsedJson || {
    answer: result.stdout,
    citations: [],
  }

  payload.answer = enrichCharacterImageActions(payload.answer || '', data.messages)

  Sentry.logger.info(Sentry.logger.fmt`Answer generated for conversation ${conversationId}`, {
    conversation_id: conversationId,
    answer_length: (payload.answer || '').length,
    citation_count: Array.isArray(payload.citations) ? payload.citations.length : 0,
  })

  const assistantMsgId = await insertConversationMessage({
    conversationId,
    role: 'assistant',
    content: payload.answer || '',
    promptMessageId: userMsgId,
    citations: payload.citations || [],
  })

  ctx.body = { ...payload, userMessageId: userMsgId, assistantMessageId: assistantMsgId }

  // Fire-and-forget: rebuild the per-user master wiki after each answer when
  // the feature flag is enabled and the user's wiki is stale (> 30 min).
  // We only rebuild if this conversation has an idea file (wikiMessage) so
  // the user has at least one wiki to aggregate.
  if (config.userWikiEnabled && userId && userId > 0 && wikiMessage) {
    ;(async () => {
      try {
        const stale = await isUserWikiStale(userId)
        if (!stale) return
        const conversationWikis = await getConversationWikisForUser(userId)
        if (!conversationWikis.length) return
        const content = await buildUserWikiViaApi({ userId, conversationWikis })
        await upsertUserWiki(userId, content, conversationWikis.length)
        logger.info(
          { userId, sourceCount: conversationWikis.length },
          'user master wiki rebuilt',
        )
      } catch (err) {
        logger.warn({ err, userId }, 'user master wiki rebuild failed')
        Sentry.captureException(err, { tags: { feature: 'user-wiki' }, extra: { userId } })
      }
    })()
  }

  // Fire-and-forget: for "inspired chapter/poem/story" style answers, either
  // (a) reuse an existing cross-conversation image whose description matches
  // semantically (70% when a match is found), or (b) generate a fresh one
  // (30% when a match exists; otherwise the legacy 50% roll). In both cases
  // the frontend picks up the update on its next poll. We intentionally do
  // NOT await this — the user already has their text answer.
  if (isEligibleForImageAugmentation(question, payload.answer || '')) {
    const imageQuestion = buildAutoImageQuestion(question, payload.answer || '')
    const originalCitations = payload.citations || []
    const preferredSourceFiles = data.files.map((f) => f.original_name)
    // Query text mirrors the "PROMPT: …\n\nDESCRIPTION: …" shape we embed
    // at registration time so exact-prompt re-asks and semantic
    // description matches both hit with the same vector.
    const reuseQueryText =
      `PROMPT: ${question.trim()}\n\nDESCRIPTION: ${(payload.answer || '').slice(0, 1500).trim()}`
    ;(async () => {
      try {
        const match = await findReusableImage({
          queryText: reuseQueryText,
          excludeConversationId: conversationId,
          preferredSourceFiles,
        })

        const images = characterImages(data.messages)
        const autoReferences = referencesForQuestion(imageQuestion, images)
        if (match && !autoReferences.length && shouldReuseImage()) {
          const reusedUrl = `/api/storage/${match.conversation_id}/${match.file_name}`
          const reused = {
            imageUrl: reusedUrl,
            imageTitle: match.image_title || 'Inspired Image',
            imageDescription: match.image_prompt || match.image_title || '',
            sourceConversationId: match.conversation_id,
            sourceImageId: match.image_id,
          }
          logger.info(
            {
              conversationId,
              assistantMsgId,
              sourceConversationId: match.conversation_id,
              sourceImageId: match.image_id,
              distance: match.distance,
            },
            'reused cross-conversation image',
          )
          await appendToMessageContent({
            messageId: assistantMsgId,
            contentToAppend: renderReusedImageMarkdown(reused),
            citations: mergeCitationsWithReusedImage(originalCitations, reused),
          })
          return
        }

        // No usable match — fall back to the original coin-flip gate.
        if (!shouldAutoGenerateImage(question, payload.answer || '')) return

        logger.info(
          { conversationId, assistantMsgId, answerLen: (payload.answer || '').length },
          'auto-image generation start',
        )
        const referenceImagePaths = autoReferences.length ? await resolveReferenceImagePaths({
          explicitFileNames: autoReferences, allowedGeneratedFileNames: images.map(image => image.fileName),
          files: data.files, storageRoot: config.storageRoot, storageDir,
          hydrateFromGcs: (storageKey, localPath) => hydrateCharacterReference({
            storageKey, localPath, images, storageRoot: config.storageRoot, getImage: getGeneratedImageById,
            download: config.storageProvider === 'gcs' ? downloadFromGcs : undefined,
          }),
        }) : []
        const result = await generateImage({
          referenceImagePaths,
          referenceImageInstruction: referenceCharacterInstruction(autoReferences, images),
          question: imageQuestion,
          storageDir,
          welcomeMessages,
          collectionName: data.conversation!.vector_collection_name,
          conversationId,
          chatHistory: chatHistory.slice(-6),
          quality: 'low',
          conversationLanguageCode: conversationLanguage.code || undefined,
          conversationLanguageName: conversationLanguage.nativeName || undefined,
        })
        // Persist to GCS so it survives Cloud Run instance turnover.
        if (config.storageProvider === 'gcs' && config.gcsBucket) {
          try {
            const localPath = path.join(storageDir, result.file_name)
            const gcsKey = `${data.conversation!.storage_namespace}/${result.file_name}`
            await uploadLocalFileToGcs(localPath, gcsKey, 'image/png')
          } catch (err) {
            logger.error({ err, fileName: result.file_name }, 'failed to upload auto-image to GCS')
          }
        }
        const imageUrl = `/api/storage/${conversationId}/${result.file_name}`
        const imageSources = (result.rag_sources || []).map((s) => ({
          fileName: s.file_name,
          chunkId: s.chunk_id,
          text: s.text,
          section: s.section ?? null,
          page: s.page ?? null,
        }))
        const autoResult = {
          fileName: result.file_name,
          imageUrl,
          imageTitle: (result.image_title || 'Illustration') + (result.characters?.length ? ` (${result.characters.join(', ')})` : ''),
          characters: result.characters || [],
          imagePrompt: result.image_prompt,
          imageSources,
        }
        const contentToAppend = renderAutoImageMarkdown(
          autoResult,
          Array.isArray(originalCitations) ? originalCitations.length : 0,
        )
        await appendToMessageContent({
          messageId: assistantMsgId,
          contentToAppend,
          citations: mergeCitationsWithImage(originalCitations, autoResult),
        })

        // Register the new image for future cross-conversation reuse.
        try {
          const imageId = await insertGeneratedImage({
            conversationId,
            messageId: assistantMsgId,
            storageNamespace: data.conversation!.storage_namespace,
            fileName: result.file_name,
            imageTitle: result.image_title || null,
            imagePrompt: result.image_prompt || null,
            userPrompt: question,
            sourceOriginalNames: preferredSourceFiles,
            sourceSizeBytes: data.files.map((f) => Number(f.size_bytes)),
          })
          await registerReusableImage({
            imageId,
            conversationId,
            storageNamespace: data.conversation!.storage_namespace,
            fileName: result.file_name,
            imageTitle: result.image_title,
            imagePrompt: result.image_prompt,
            userPrompt: question,
            sourceOriginalNames: preferredSourceFiles,
          })
        } catch (err) {
          logger.warn({ err, conversationId, assistantMsgId }, 'failed to register auto-image')
        }

        logger.info(
          { conversationId, assistantMsgId, fileName: result.file_name },
          'auto-image generation done',
        )
      } catch (err) {
        logger.error({ err, conversationId, assistantMsgId }, 'auto-image generation failed')
        Sentry.captureException(err, {
          tags: { feature: 'auto-image' },
          extra: { conversationId, assistantMsgId },
        })
      }
    })()
  }
})
