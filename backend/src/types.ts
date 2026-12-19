export type ConversationStatus = 'uploading' | 'processing' | 'ready' | 'failed'
export type ConversationRole = 'owner' | 'editor' | 'participant' | 'viewer'

export type ConversationRecord = {
  id: string
  salt: string
  display_name: string | null
  is_public?: boolean
  status: ConversationStatus
  storage_namespace: string
  vector_collection_name: string
  indexing_mode: string
  error_message: string | null
  parent_message_id: string | null
  parent_conversation_id: string | null
  updated_at?: Date
}

export type UploadedFileRecord = {
  created_at?: string
  id: string
  conversation_id: string
  original_name: string
  stored_name: string
  mime_type: string
  size_bytes: number
  storage_key: string
  metadata_json?: Record<string, unknown>
}

export type SuggestedQuestionRecord = {
  id: string
  conversation_id: string
  message_id: string | null
  question: string
  sort_order: number
}

export type AccessRequestRecord = {
  id: string
  conversation_id: string
  display_name: string
  status: 'pending' | 'approved' | 'rejected'
  editor_token: string | null
}

export type AccessTokenRecord = {
  token: string
  conversation_id: string
  role: 'owner' | 'editor'
}

export type ConversationMessageRecord = {
  id: string
  conversation_id: string
  role: 'user' | 'assistant'
  content: string
  is_introduction?: boolean
  disabled?: boolean
  prompt_message_id?: string | null
  citations_json: MessageCitations | null
  user_id: number
  created_at?: string
}

export type UserFingerprintRecord = {
  fingerprint: string
  user_id: number
}


export type Citation = {
  chunkId?: string
  citationNumber?: number
  [key: string]: unknown
}

export type CitationMetadata = {
  citations?: Citation[]
  _uploadedFileNames?: string[]
  _generatedImageDescription?: string
  _imageSources?: Citation[]
  _imageCharacters?: string[]
  _reusedImage?: { sourceConversationId: string; sourceImageId: string }
}

// Stored messages use either a citation array or an object carrying image/upload metadata.
// Arrays may be read through the same optional metadata properties for legacy callers.
export type MessageCitations = CitationMetadata | (Citation[] & CitationMetadata)
