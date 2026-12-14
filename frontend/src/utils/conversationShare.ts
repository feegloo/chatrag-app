const shareTokens = new Map<string, string>()

export function setConversationShareToken(conversationId: string, token: string): void {
  if (token) shareTokens.set(conversationId, token)
  else shareTokens.delete(conversationId)
}

export function getConversationShareToken(conversationId: string): string {
  return shareTokens.get(conversationId) || ''
}

export function buildConversationShareUrl(origin: string, conversationId: string, isPublic: boolean, token: string): string {
  const url = new URL(`/c/${encodeURIComponent(conversationId)}`, origin)
  if (isPublic && token) url.searchParams.set('t', token)
  return url.href
}


/** A participant role is granted only after the backend validates a public link token. */
export function canEditConversationMessages(status: { role: string; isPublic?: boolean }): boolean {
  return status.role === 'owner' || status.role === 'editor' ||
    (status.role === 'participant' && status.isPublic === true)
}
