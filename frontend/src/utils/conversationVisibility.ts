import type { ConversationStatus } from '../api'

export function isPrivateVisitor(conversation: Pick<ConversationStatus, 'role'>): boolean {
  return conversation.role === 'viewer'
}
