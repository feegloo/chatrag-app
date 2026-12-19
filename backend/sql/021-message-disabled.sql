-- Preserve every existing disabled flag while retiring the old column name.
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema = current_schema() AND table_name = 'conversation_messages' AND column_name = 'deleted') THEN
    IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema = current_schema() AND table_name = 'conversation_messages' AND column_name = 'disabled') THEN
      UPDATE conversation_messages SET disabled = COALESCE(disabled, FALSE) OR COALESCE(deleted, FALSE);
      ALTER TABLE conversation_messages DROP COLUMN deleted;
    ELSE
      ALTER TABLE conversation_messages RENAME COLUMN deleted TO disabled;
    END IF;
  END IF;
END $$;
ALTER TABLE conversation_messages ADD COLUMN IF NOT EXISTS disabled BOOLEAN NOT NULL DEFAULT FALSE;
