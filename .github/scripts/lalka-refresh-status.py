"""Read-only verification of the scoped refresh against its pre-change snapshot."""
import json
import os
from collections import Counter

import psycopg2
from google.cloud import storage

cid = '7oGhclnz27qE0gwf'
bucket = storage.Client().bucket(os.environ['GCS_BUCKET'])
before = json.loads(bucket.blob(f'indexing-artifacts/{cid}/before-embedding-large-v1.json').download_as_text())
with psycopg2.connect(os.environ['DATABASE_URL'], connect_timeout=15) as conn:
    with conn.cursor() as cur:
        cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        cur.execute('SELECT chunk_id, document, metadata, vector_dims(embedding) FROM rag_vectors WHERE collection_name=%s ORDER BY chunk_id', (before['collection'],))
        rows = cur.fetchall()
        cur.execute('SELECT id, content, citations_json FROM conversation_messages WHERE conversation_id=%s ORDER BY id', (cid,))
        messages = cur.fetchall()
        cur.execute("SELECT id FROM conversation_messages WHERE conversation_id=%s AND ((is_internal=TRUE AND internal_kind='wiki') OR (is_internal=FALSE AND citations_json ? '_uploadedFileNames'))", (cid,))
        derived = {r[0] for r in cur.fetchall()}
        cur.execute("""SELECT state, wait_event_type, wait_event,
            round(extract(epoch from (now()-query_start)))::int,
            CASE WHEN query LIKE 'SELECT pg_try_advisory_lock%' THEN 'refresh_lock'
                 WHEN query LIKE 'UPDATE rag_vectors%' THEN 'vector_update'
                 WHEN query LIKE 'SELECT chunk_id%' THEN 'read_vectors'
                 ELSE 'other' END
            FROM pg_stat_activity WHERE usename=current_user AND pid<>pg_backend_pid()
            ORDER BY query_start""")
        activity = cur.fetchall()

def source(rows):
    return [[r[0], r[1], {k:v for k,v in r[2].items() if k != '_embedding_model'}] for r in rows]

result = {
    'database_activity': activity,
    'chunks': len(rows),
    'models': dict(Counter(f'{r[2].get("_embedding_model", "legacy")}:{r[3]}' for r in rows)),
    'source_ids_text_pages_preserved': source(rows) == source(before['chunks']),
    'messages_before': len(before['messages']),
    'messages_now': len(messages),
    'episode_and_image_messages_unchanged': [list(r) for r in messages if r[0] not in derived] == [r for r in before['messages'] if r[0] not in derived],
    'all_message_ids_and_citations_unchanged': [[r[0],r[2]] for r in messages] == [[r[0],r[2]] for r in before['messages']],
    'derived_messages_changed': [r[0] for r in messages if r[0] in derived and r[1] != next(old[1] for old in before['messages'] if old[0] == r[0])],
}
bucket.blob(f'indexing-artifacts/{cid}/embedding-large-refresh-status-v1.json').upload_from_string(json.dumps(result), content_type='application/json')
print(json.dumps(result))
