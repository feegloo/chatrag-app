"""Read-only per-conversation inventory; never regenerates or deletes vectors."""
import hashlib
import json
import os
from datetime import datetime, timezone

import psycopg2
from google.cloud import storage

with psycopg2.connect(os.environ['DATABASE_URL'], connect_timeout=15) as conn:
    conn.set_session(readonly=True)
    with conn.cursor() as cur:
        cur.execute("SET LOCAL statement_timeout='90s'")
        cur.execute("""SELECT collection_name,count(*),
            md5(string_agg(md5(chunk_id||document||embedding::text||metadata::text),'' ORDER BY chunk_id)),
            array_agg(DISTINCT vector_dims(embedding)),
            array_agg(DISTINCT coalesce(metadata->>'_embedding_model','legacy')),
            count(DISTINCT metadata->>'page'), count(DISTINCT metadata->>'chapter_number')
            FROM rag_vectors GROUP BY collection_name ORDER BY collection_name""")
        collections = {r[0]:dict(vectors=r[1],checksum=r[2],dimensions=r[3],models=r[4],pages=r[5],chapters=r[6]) for r in cur.fetchall()}
        cur.execute("""WITH files AS (
              SELECT conversation_id,string_agg(DISTINCT original_name, '; ' ORDER BY original_name) names,
                     count(*) file_count FROM uploaded_files GROUP BY conversation_id
            ) SELECT c.id,coalesce(nullif(c.display_name,''),f.names,t.title,'Rozmowa '||c.id),
                c.vector_collection_name,c.storage_namespace,c.status,
                coalesce(f.file_count,0),c.parent_conversation_id,c.parent_message_id
            FROM conversations c LEFT JOIN files f ON f.conversation_id=c.storage_namespace
            LEFT JOIN LATERAL (
                SELECT substring(m.content from '(?m)^#{1,2} +([^' || chr(10) || ']+)') title
                FROM conversation_messages m WHERE m.conversation_id=c.id AND m.role='assistant'
                  AND m.is_internal=FALSE AND m.content ~ '(?m)^#{1,2} +'
                ORDER BY m.created_at LIMIT 1
            ) t ON TRUE
            ORDER BY c.created_at,c.id""")
        conversations=[]
        for cid,name,collection,namespace,status,files,parent,pm in cur.fetchall():
            data=collections.get(collection,{})
            conversations.append(dict(id=cid,name=name,collection=collection,namespace=namespace,
                status=status,files=files,parent=parent,parent_message=pm,
                vectors=data.get('vectors',0),dimensions=data.get('dimensions',[]),models=data.get('models',[]),
                pages=data.get('pages',0),chapters=data.get('chapters',0),migrated_from_chroma=0,
                vector_status='present_in_postgres' if data else ('missing_historical_index' if files else 'no_document_index')))

fingerprint=hashlib.sha256(json.dumps(collections,sort_keys=True).encode()).hexdigest()
client=storage.Client()
bucket=client.bucket(os.environ['GCS_BUCKET'])
baseline=bucket.blob('verification-results/vector-retirement-baseline-v1.json')
phase=os.environ.get('VECTOR_REPORT_PHASE','before')
comparison=None
if phase=='before':
    if not baseline.exists(): baseline.upload_from_string(json.dumps(collections),content_type='application/json')
else:
    original=json.loads(baseline.download_as_text())
    comparison={'baseline_collections':len(original),
      'unchanged_collections':sum(collections.get(k)==v for k,v in original.items()),
      'missing_or_changed_collections':[k for k,v in original.items() if collections.get(k)!=v]}
result={'read_at_utc':datetime.now(timezone.utc).isoformat(),'phase':phase,
        'source_chroma_available':False,'migrated_from_chroma':0,
        'note':'No durable Chroma source was found in the prior revision and GCS inventory. Existing PostgreSQL vectors were retained; missing historical indexes were not regenerated.',
        'vectors':sum(c['vectors'] for c in collections.values()),'collection_count':len(collections),
        'vector_fingerprint':fingerprint,'baseline_comparison':comparison,
        'conversations':conversations,'collections':collections}
bucket.blob(os.environ['VECTOR_REPORT_OBJECT']).upload_from_string(json.dumps(result,ensure_ascii=False),content_type='application/json')
print('VECTOR_REPORT_READY='+json.dumps({'vectors':result['vectors'],'collections':result['collection_count'],'conversations':len(conversations),'baseline_comparison':comparison}))
if comparison and comparison['missing_or_changed_collections']:
    raise RuntimeError('Existing vector data changed; inspect report before declaring preservation')
