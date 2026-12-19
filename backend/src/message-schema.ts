/** Applied lazily so deployments with a sleeping database retry on first use. */
export const MESSAGE_SCHEMA_SQL = `ALTER TABLE conversation_messages ADD COLUMN IF NOT EXISTS deleted BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE conversation_messages ADD COLUMN IF NOT EXISTS prompt_message_id TEXT;
ALTER TABLE conversation_messages ADD COLUMN IF NOT EXISTS prompt_link_resolved BOOLEAN NOT NULL DEFAULT FALSE;

-- Legacy turns had no explicit reply relation. Link only an immediately
-- preceding user message, never another assistant or an upload introduction.
-- Resolve once: changing chronology must never infer a different legacy link.
WITH ordered AS (
  SELECT id, role, LAG(id) OVER turn AS previous_id, LAG(role) OVER turn AS previous_role, LAG(created_at) OVER turn AS previous_created_at, LAG(role, 2) OVER turn AS earlier_role
  FROM conversation_messages WHERE is_internal = FALSE
  WINDOW turn AS (PARTITION BY conversation_id ORDER BY created_at, id)
)
UPDATE conversation_messages m SET prompt_message_id = ordered.previous_id
FROM ordered WHERE m.id = ordered.id AND m.role = 'assistant'
  AND m.prompt_message_id IS NULL AND ordered.previous_role = 'user'
  AND m.prompt_link_resolved = FALSE
  AND ordered.previous_created_at < m.created_at
  AND ordered.earlier_role IS DISTINCT FROM 'user'
  AND NOT COALESCE(m.citations_json::jsonb ? '_uploadedFileNames', FALSE);
UPDATE conversation_messages SET prompt_link_resolved = TRUE WHERE prompt_link_resolved = FALSE;
ALTER TABLE conversation_messages ALTER COLUMN prompt_link_resolved SET DEFAULT TRUE;
`
