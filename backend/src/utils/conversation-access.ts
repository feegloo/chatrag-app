import type { ConversationMessageRecord, ConversationRecord, ConversationRole } from '../types.js'

export function canPostToConversation(role: ConversationRole, conversation: ConversationRecord | null): boolean {
  return Boolean(conversation && (role === 'owner' || role === 'editor' || conversation.is_public === true))
}

export function visibleConversationMessages(
  conversation: ConversationRecord,
  messages: ConversationMessageRecord[],
  role: ConversationRole,
): ConversationMessageRecord[] {
  if (role !== 'viewer' || conversation.is_public === true) return messages
  // Private visitors receive only the document introduction, never chat history.
  const welcome = messages.find(message => message.role === 'assistant' &&
    ((!conversation.parent_message_id && !conversation.parent_conversation_id) ||
      (message.citations_json && !Array.isArray(message.citations_json) && message.citations_json._uploadedFileNames)))
  return welcome ? [welcome] : []
}
