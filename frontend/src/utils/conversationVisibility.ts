import type { ConversationStatus } from '../api'

export function isPrivateVisitor(conversation: Pick<ConversationStatus, 'role' | 'isPublic' | 'parentMessageId' | 'parentConversationId'>): boolean {
  return conversation.role === 'viewer' && conversation.isPublic !== true &&
    !conversation.parentMessageId && !conversation.parentConversationId
}
