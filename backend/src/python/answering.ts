import { config } from '../config.js'
import type { PromptFile } from '../utils/file-urls.js'

export async function answerQuestion(options: {
  conversationId: string
  collectionName: string
  question: string
  chatHistory?: { role: string; content: string; timestamp?: string }[]
  welcomeMessages?: string[]
  imageFilePaths?: string[]
  conversationImagePaths?: string[]
  fileMetadata?: Record<string, unknown>
  /**
   * Uploaded files with their original name, stored (hashed) name and an
   * absolute `/api/storage` URL (or null when no public origin is known).
   * Python uses it to show real file names and links in the answer prompt.
   */
  uploadedFiles?: PromptFile[]
  storageDir?: string
  previousSuggestedQuestions?: string[]
  conversationName?: string
  conversationLanguageCode?: string
  conversationLanguageName?: string
  /**
   * Per-conversation internal "idea file" generated at indexing time. When
   * provided, the Python answering pipeline injects it as a structured
   * Section 3a in ANSWER_PROMPT so the LLM has a compounding map of
   * entities/relationships instead of re-deriving them from chunks every turn.
   */
  wikiMessage?: string
  /**
   * Cross-conversation master wiki for this user (Section 3b).  Synthesises
   * wikis from all the user's conversations into a cross-topic knowledge map.
   * Injected after Section 3a — only present when USER_WIKI_ENABLED=true.
   */
  userWikiMessage?: string
  /**
   * Chunks already cited in previous messages with their globally-assigned
   * citation numbers.  Passed to Python so that source numbering stays
   * consistent across turns: same chunk keeps its number, new chunks
   * continue from the highest number assigned so far.
   */
  previousCitations?: { chunkId: string; globalNumber: number }[]
  requestId?: string
}) {
  const response = await fetch(`${config.pythonServerUrl}/answer`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      ...(options.requestId ? { 'X-Request-Id': options.requestId } : {}),
    },
    body: JSON.stringify({
      conversation_id: options.conversationId,
      collection_name: options.collectionName,
      question: options.question,
      chat_history: options.chatHistory || null,
      welcome_messages: options.welcomeMessages || [],
      image_file_paths: options.imageFilePaths || null,
      file_metadata: options.fileMetadata || null,
      uploaded_files: options.uploadedFiles?.length ? options.uploadedFiles : null,
      storage_dir: options.storageDir || null,
      previous_suggested_questions: options.previousSuggestedQuestions || null,
      conversation_name: options.conversationName || null,
      conversation_language_code: options.conversationLanguageCode || null,
      conversation_language_name: options.conversationLanguageName || null,
      wiki_message: options.wikiMessage || null,
      user_wiki_message: options.userWikiMessage || null,
      previous_citations: options.previousCitations?.length ? options.previousCitations : null,
    }),
  })

  if (!response.ok) {
    const text = await response.text()
    throw new Error(`Python server error (${response.status}): ${text}`)
  }

  const parsedJson = await response.json()
  return {
    stdout: JSON.stringify(parsedJson),
    stderr: '',
    parsedJson,
    stdoutLogPath: '',
    stderrLogPath: '',
  }
}
