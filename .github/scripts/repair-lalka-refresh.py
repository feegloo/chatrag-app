"""Cancel only the stalled Lalka vector update, then retry with bounded SQL batches."""
import json
import os
import time

from google.cloud import storage

import refresh_document_index as refresh
from shared.postgres_vectors import _cursor

bucket = storage.Client().bucket(os.environ['GCS_BUCKET'])
before = json.loads(bucket.blob(f'indexing-artifacts/{refresh.CONVERSATION_ID}/before-embedding-large-v1.json').download_as_text())
collection = before['collection']
with _cursor(os.environ['DATABASE_URL']) as cur:
    cur.execute("""SELECT pid FROM pg_stat_activity WHERE usename=current_user
        AND datname=current_database() AND pid<>pg_backend_pid() AND state='active'
        AND query LIKE 'UPDATE rag_vectors AS r SET embedding%%'
        AND position(%s in query)>0""", (collection,))
    pids = [r[0] for r in cur.fetchall()]
    if len(pids) > 1:
        raise RuntimeError('Multiple matching updates; refusing ambiguous cancellation')
    for pid in pids:
        cur.execute('SELECT pg_cancel_backend(%s)', (pid,))
        if not cur.fetchone()[0]:
            raise RuntimeError('Could not cancel the stalled Lalka write')
    print(json.dumps({'cancelled_scoped_updates': len(pids)}), flush=True)

for _ in range(60):
    with _cursor(os.environ['DATABASE_URL']) as cur:
        cur.execute('SELECT pg_try_advisory_lock(hashtext(%s))', ('refresh-' + refresh.CONVERSATION_ID,))
        free = cur.fetchone()[0]
        if free:
            cur.execute('SELECT pg_advisory_unlock(hashtext(%s))', ('refresh-' + refresh.CONVERSATION_ID,))
    if free:
        break
    time.sleep(2)
else:
    raise RuntimeError('Previous refresh did not release its lock; no retry started')

# Also supports a still-current runtime image built before the batch-size fix.
execute_values = refresh.execute_values

def bounded_values(cursor, sql, rows, **kwargs):
    kwargs['page_size'] = 32
    return execute_values(cursor, sql, rows, **kwargs)

refresh.execute_values = bounded_values
refresh.main()
