"""Read existing Lalka vectors and real prompt history; never reindex or write SQL."""
import json
import hashlib
import os
import re
import sys
import tempfile
from collections import Counter
from pathlib import Path

import psycopg2

sys.path.insert(0, '/app/python/src')
cid = os.getenv('RAG_AUDIT_CONVERSATION', '7oGhclnz27qE0gwf')
result = {}
with psycopg2.connect(os.environ['DATABASE_URL'], connect_timeout=15) as conn:
    conn.set_session(readonly=True)
    with conn.cursor() as cur:
        cur.execute("SET LOCAL statement_timeout = '30s'")
        cur.execute("SELECT column_name FROM information_schema.columns WHERE table_schema=current_schema() AND table_name='conversation_messages' AND column_name IN ('disabled','deleted')")
        state_columns = [row[0] for row in cur.fetchall()]
        assert state_columns == ['disabled'], state_columns
        cur.execute('SELECT count(*), count(*) FILTER (WHERE disabled) FROM conversation_messages')
        total_messages, disabled_messages = cur.fetchone()
        result['message_state_schema'] = {'column': 'disabled', 'total_messages': total_messages, 'disabled_messages': disabled_messages}
        if cid == '7oGhclnz27qE0gwf':
            cur.execute("SELECT count(*),count(DISTINCT collection_name),count(*) FILTER (WHERE vector_dims(embedding)>0) FROM rag_vectors")
            total, collections, valid = cur.fetchone()
            cur.execute("SELECT coalesce(metadata->>'_embedding_model','legacy'),vector_dims(embedding),count(*) FROM rag_vectors GROUP BY 1,2")
            models = [list(row) for row in cur.fetchall()]
            cur.execute("SELECT count(DISTINCT c.vector_collection_name),count(DISTINCT c.vector_collection_name) FILTER (WHERE EXISTS (SELECT 1 FROM rag_vectors r WHERE r.collection_name=c.vector_collection_name)) FROM conversations c WHERE EXISTS (SELECT 1 FROM uploaded_files f WHERE f.conversation_id=c.id)")
            referenced, populated = cur.fetchone()
            result['database_inventory'] = {'vectors':total,'collections':collections,'nonempty_vectors':valid,'models_and_dimensions':models,'file_collections_referenced':referenced,'file_collections_with_vectors':populated}
        cur.execute("SELECT extversion FROM pg_extension WHERE extname='vector'")
        result['pgvector_version'] = cur.fetchone()[0]
        cur.execute('SELECT vector_collection_name,status FROM conversations WHERE id=%s', (cid,))
        collection, result['conversation_status'] = cur.fetchone()
        cur.execute('SELECT document,metadata,vector_dims(embedding) FROM rag_vectors WHERE collection_name=%s', (collection,))
        chunks = cur.fetchall()
        result['vectors'] = len(chunks)
        result['embedding_models_and_dimensions'] = dict(Counter(f'{m.get("_embedding_model", "legacy")}:{dim}' for _,m,dim in chunks))
        result['pages'] = len({str(m.get('page')) for _,m,_ in chunks if m.get('page') is not None})
        chapter_metadata = {m['chapter_number']:m for _,m,_ in chunks if m.get('chapter_number') is not None}
        result['chapter_count'] = len(chapter_metadata)
        result['chapter_examples'] = [{k:m.get(k) for k in ('chapter_number','chapter_name','chapter_start_page','chapter_end_page')} for _,m in sorted(chapter_metadata.items())[:5]]
        cur.execute("SELECT content FROM conversation_messages WHERE conversation_id=%s AND is_internal=TRUE AND internal_kind='wiki' ORDER BY created_at DESC LIMIT 1", (cid,))
        wiki_row = cur.fetchone()
        wiki = wiki_row[0] if wiki_row else ''
        result['wiki_characters'] = len(wiki)
        cur.execute("SELECT created_at,operation,model,prompt_tokens,prompt_text FROM prompt_history WHERE conversation_id=%s AND operation='rag.answer' ORDER BY created_at DESC LIMIT 3", (cid,))
        result['recent_real_prompts'] = []
        for created,operation,model,tokens,prompt in cur.fetchall():
            result['recent_real_prompts'].append({
                'prompt_sha256':hashlib.sha256(prompt.encode()).hexdigest(),
                'prompt_characters':len(prompt),
                'source_context_role':'human' if '[human]' in prompt and '[Source ' in prompt.split('[human]',1)[1] else 'unconfirmed',
                'created_at':str(created), 'operation':operation, 'model':model, 'prompt_tokens':tokens,
                'source_labels':len(re.findall(r'\[Source \d+\]', prompt)),
                'exact_stored_fragments_in_prompt':sum(bool(text) and text in prompt for text,_,_ in chunks),
                'full_chapter_in_prompt':'[Full Chapter ' in prompt,
                'current_wiki_prefix_in_prompt':bool(wiki) and wiki[:200] in prompt,
            })

from google.cloud import storage
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda
from shared import rag
from shared.config import get_settings

result['configured_vector_backend'] = get_settings().vector_backend
captured = {}
def model(prompt):
    captured['text'] = '\n'.join(str(m.content) for m in prompt.to_messages())
    return AIMessage(content='RAG-AUDIT-OK [1]')
def traced(*, chain, params, **kwargs):
    return chain.invoke(params).content, {}

question = ('Kim jest Tomasz Łęcki i jak wygląda jego mieszkanie?' if cid == '7oGhclnz27qE0gwf'
            else 'Jak poradnik opisuje piąty etap gojenia i jak długo on trwa?')
rows = rag.query_chunks(collection, cid, question, 3, 1.5)
assert rows, 'No matching Lalka vectors returned'
result['live_retrieval'] = [{'page':r.get('page'),'chapter_number':r.get('chapter_number'),'chapter_name':r.get('chapter_name'),'distance':r.get('distance'),'text_characters':len(r['text'])} for r in rows]
rag.get_llm = lambda: RunnableLambda(model)
rag.traced_llm_call = traced
with tempfile.TemporaryDirectory() as directory:
    bucket = storage.Client().bucket(os.environ['GCS_BUCKET'])
    for name in ('_chapters.json','_raw_text.json'):
        blob = bucket.blob(f'indexing-artifacts/{cid}/{name}')
        if blob.exists():
            blob.download_to_filename(str(Path(directory, name)))
    rag.answer_with_citations(collection_name=collection, conversation_id=cid, question=question,
        top_k=3, wiki_message=wiki, storage_dir=directory,
        conversation_language_code='pl', conversation_language_name='Polski')
text = captured['text']
result['verified_model_input'] = {
    'retrieved_text_present':any(r['text'] in text for r in rows),
    'full_chapter_present':'[Full Chapter ' in text,
    'wiki_present':bool(wiki) and wiki in text,
    'paid_generation_requests':0,
    'embedding_query':'real OpenAI embedding and PostgreSQL retrieval',
}
assert result['verified_model_input']['retrieved_text_present']
print('LALKA_RAG_AUDIT='+json.dumps(result, ensure_ascii=False))

# Use the existing runtime identity if the deploy identity cannot view logs.
try:
    import datetime
    import google.auth
    from google.auth.transport.requests import AuthorizedSession
    credentials, project_id = google.auth.default(scopes=['https://www.googleapis.com/auth/cloud-platform'])
    since = (datetime.datetime.now(datetime.timezone.utc)-datetime.timedelta(hours=2)).isoformat()
    log_response = AuthorizedSession(credentials).post(
        'https://logging.googleapis.com/v2/entries:list',
        json={'resourceNames':['projects/'+project_id],
              'filter':f'resource.type="cloud_run_revision" AND resource.labels.service_name="chatrag" AND "{cid}" AND timestamp>="{since}"',
              'orderBy':'timestamp desc','pageSize':100},timeout=30)
    evidence = []
    if log_response.ok:
        for entry in log_response.json().get('entries',[]):
            message = entry.get('textPayload') or entry.get('jsonPayload',{}).get('message','')
            if '[FULL PROMPT]' in message or '[Q&A LOG] conversation=' in message:
                evidence.append({'timestamp':entry.get('timestamp'),'message':message[:500]})
    result['runtime_cloud_logging'] = {'http_status':log_response.status_code,'prompt_evidence':evidence}
except Exception as error:
    result['runtime_cloud_logging'] = {'available':False,'error_type':type(error).__name__}
