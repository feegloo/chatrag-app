"""Re-embed one existing PDF index without changing source IDs or conversation history.

Administrative Cloud Run task, intentionally scoped to the existing Lalka conversation.
No HTTP endpoint or public token can invoke this operation.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import tempfile
from pathlib import Path

from psycopg2.extras import Json, execute_values

from shared.config import get_settings
from shared.postgres_vectors import _cursor
from shared.vector_store import embed_texts

CONVERSATION_ID = "7oGhclnz27qE0gwf"
TARGET_MODEL = "text-embedding-3-large"
logger = logging.getLogger(__name__)


def fingerprint(rows) -> str:
    return hashlib.sha256(json.dumps(rows, sort_keys=True, default=str).encode()).hexdigest()


def validate_pdf_scope(files, chunks):
    if len(files) != 1:
        raise ValueError("Expected exactly one uploaded PDF; refusing a broader refresh")
    file = files[0]
    if "lalka" not in file[0].lower() or not file[0].lower().endswith(".pdf"):
        raise ValueError("The uploaded file is not the expected Lalka PDF")
    if not chunks:
        raise ValueError("Existing PDF index is empty; refusing to replace source identifiers")
    names = {file[0], file[1]}
    for _, _, metadata, _ in chunks:
        if metadata.get("file_name") not in names:
            raise ValueError("Index contains another file; refusing to re-embed it")
        if metadata.get("conversation_id") != CONVERSATION_ID:
            raise ValueError("Index belongs to another conversation")


def read_chunks(cursor, collection, *, lock=False):
    cursor.execute(
        "SELECT chunk_id, document, metadata, embedding::text FROM rag_vectors "
        "WHERE collection_name = %s ORDER BY chunk_id" + (" FOR UPDATE" if lock else ""),
        (collection,),
    )
    return cursor.fetchall()


def source_identity(chunks):
    return [
        (cid, document, {k: v for k, v in meta.items() if k != "_embedding_model"})
        for cid, document, meta, _ in chunks
    ]


def replace_vectors(cursor, rows):
    execute_values(
        cursor,
        """UPDATE rag_vectors AS r SET embedding = v.embedding::vector,
                  metadata = v.metadata::jsonb
           FROM (VALUES %s) AS v(collection_name, chunk_id, embedding, metadata)
           WHERE r.collection_name = v.collection_name AND r.chunk_id = v.chunk_id""",
        rows,
        page_size=32,
    )


def verify_update_statement(database_url):
    """Exercise the exact SQL against a temporary table before touching the PDF."""
    with _cursor(database_url) as cursor:
        cursor.execute("CREATE TEMP TABLE rag_vectors (LIKE public.rag_vectors INCLUDING ALL)")
        cursor.execute(
            "INSERT INTO rag_vectors VALUES (%s, %s, %s, %s::vector, %s)",
            ("preflight", "unchanged-id", "unchanged-text", "[0.1,0.2]",
             Json({"page": 200})),
        )
        replace_vectors(cursor, [("preflight", "unchanged-id", str([0.0] * 3072),
                                  Json({"page": 200, "_embedding_model": TARGET_MODEL}))])
        cursor.execute("SELECT chunk_id, document, vector_dims(embedding), metadata "
                       "FROM rag_vectors")
        row = cursor.fetchone()
        if row != ("unchanged-id", "unchanged-text", 3072,
                   {"page": 200, "_embedding_model": TARGET_MODEL}):
            raise RuntimeError("Vector update preflight failed")
    logger.info("PostgreSQL 3072-dimension update verified using a temporary table")


def refresh_vectors(database_url, collection, chunks, vectors):
    if len(vectors) != len(chunks) or any(len(v) != 3072 for v in vectors):
        raise ValueError("Embedding response is incomplete or has unexpected dimensions")
    rows = [
        (collection, cid, str(vector), Json({**meta, "_embedding_model": TARGET_MODEL}))
        for (cid, _, meta, _), vector in zip(chunks, vectors, strict=True)
    ]
    with _cursor(database_url) as cursor:
        # Short transaction: API calls have already completed. All rows switch together.
        cursor.execute("SELECT id FROM conversations WHERE id = %s FOR UPDATE", (CONVERSATION_ID,))
        current = read_chunks(cursor, collection, lock=True)
        if fingerprint(current) != fingerprint(chunks):
            raise RuntimeError("Index changed during embedding; no vectors were replaced")
        replace_vectors(cursor, rows)
        after = read_chunks(cursor, collection)
        if source_identity(after) != source_identity(chunks):
            raise RuntimeError("Source identity changed; rolling back")
        if any(len(json.loads(row[3])) != 3072 for row in after):
            raise RuntimeError("Mixed embedding dimensions; rolling back")


def generate_derived(bucket, file, collection):
    from shared.describe import describe_documents
    from shared.wiki import build_conversation_wiki

    original_name, stored_name, storage_key, metadata = file
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp)
        for name in ("_raw_text.json", "_page_summaries.json", "_chapters.json"):
            blob = bucket.blob(f"indexing-artifacts/{CONVERSATION_ID}/{name}")
            if blob.exists():
                blob.download_to_filename(str(directory / name))
        raw_path = directory / "_raw_text.json"
        if raw_path.exists():
            raw = json.loads(raw_path.read_text())
            text = raw.get(stored_name) or raw.get(original_name)
            if not text:
                raise ValueError("Cached PDF text does not match the uploaded book")
        else:
            # Text extraction only, no rechunking, OCR, image generation or indexing.
            import pymupdf as fitz
            pdf = directory / stored_name
            bucket.blob(storage_key).download_to_filename(str(pdf))
            with fitz.open(pdf) as document:
                pages = [page.get_text() for page in document]
            if not pages or any(len(page.strip()) < 10 for page in pages):
                raise ValueError("PDF requires OCR; keep the existing derived messages")
            text = "\n\n".join(f"# Page {i}\n\n{page}" for i, page in enumerate(pages, 1))
            raw_path.write_text(json.dumps({stored_name: text}, ensure_ascii=False))
        welcome = describe_documents(
            [{"file_path": str(directory / stored_name), "file_name": stored_name, "text": text}],
            [], language="pl", user_language="pl",
            file_metadata={stored_name: metadata or {}}, file_names=[original_name],
            file_types={stored_name: "pdf"},
        )["welcome_message"]
        if not welcome or "[mindmap]" not in welcome or "[/mindmap]" not in welcome:
            raise ValueError("New welcome has no complete mind map; keep the existing messages")
        wiki = build_conversation_wiki(
            conversation_id=CONVERSATION_ID, collection_name=collection,
            conversation_title=original_name, welcome_message=welcome,
            storage_dir=tmp, language="pl", page_count=(metadata or {}).get("page_count"),
        )
        if not wiki:
            raise ValueError("Wiki generation failed; keep the existing derived messages")
        return welcome, wiki


def refresh_messages(database_url, original, welcome_id, wiki_id, welcome, wiki):
    if not welcome_id or not wiki_id:
        raise ValueError("Existing welcome/wiki could not be identified unambiguously")
    with _cursor(database_url) as cursor:
        cursor.execute(
            "SELECT id, content, citations_json FROM conversation_messages "
            "WHERE conversation_id = %s ORDER BY id FOR UPDATE", (CONVERSATION_ID,),
        )
        if fingerprint(cursor.fetchall()) != fingerprint(original):
            raise RuntimeError("Conversation changed during generation; no messages replaced")
        for message_id, content in ((welcome_id, welcome), (wiki_id, wiki)):
            cursor.execute(
                "UPDATE conversation_messages SET content = %s "
                "WHERE conversation_id = %s AND id = %s", (content, CONVERSATION_ID, message_id),
            )
            if cursor.rowcount != 1:
                raise RuntimeError("Derived message disappeared; rolling back")
        cursor.execute(
            "SELECT id, content, citations_json FROM conversation_messages "
            "WHERE conversation_id = %s ORDER BY id", (CONVERSATION_ID,),
        )
        changed = {welcome_id, wiki_id}
        after = cursor.fetchall()
        if [(r[0], r[2]) for r in after] != [(r[0], r[2]) for r in original]:
            raise RuntimeError("Message identifiers or citations changed; rolling back")
        unchanged = [r for r in original if r[0] not in changed]
        if [r for r in after if r[0] not in changed] != unchanged:
            raise RuntimeError("Episode or image message changed; rolling back")


def main():
    from google.cloud import storage

    settings = get_settings()
    if settings.vector_backend != "postgres" or settings.llm_provider != "openai":
        raise ValueError("Refresh requires the production PostgreSQL/OpenAI index")
    bucket = storage.Client().bucket(os.environ["GCS_BUCKET"])
    marker = bucket.blob(f"indexing-artifacts/{CONVERSATION_ID}/embedding-large-refresh-v1.json")
    if marker.exists():
        logger.info("Refresh already completed: %s", marker.download_as_text())
        return
    verify_update_statement(settings.database_url)
    with _cursor(settings.database_url) as cursor:
        cursor.execute("SELECT pg_try_advisory_lock(hashtext(%s))", ("refresh-" + CONVERSATION_ID,))
        if not cursor.fetchone()[0]:
            raise RuntimeError("Another refresh is active")
        # Session lock covers the whole task, including external API calls.
        run_locked(settings, bucket, marker)


def run_locked(settings, bucket, marker):
    with _cursor(settings.database_url) as cursor:
        cursor.execute("SELECT vector_collection_name FROM conversations WHERE id = %s",
                       (CONVERSATION_ID,))
        row = cursor.fetchone()
        if not row:
            raise ValueError("Existing conversation not found")
        collection = row[0]
        cursor.execute(
            "SELECT original_name, stored_name, storage_key, metadata_json FROM uploaded_files "
            "WHERE conversation_id = %s ORDER BY id", (CONVERSATION_ID,),
        )
        files = cursor.fetchall()
        chunks = read_chunks(cursor, collection)
        validate_pdf_scope(files, chunks)
        cursor.execute(
            "SELECT id, content, citations_json FROM conversation_messages "
            "WHERE conversation_id = %s ORDER BY id", (CONVERSATION_ID,),
        )
        original = cursor.fetchall()
        cursor.execute(
            "SELECT id FROM conversation_messages WHERE conversation_id = %s "
            "AND role = 'assistant' AND is_internal = FALSE "
            "AND citations_json ? '_uploadedFileNames' ORDER BY created_at LIMIT 1",
            (CONVERSATION_ID,),
        )
        welcome_row = cursor.fetchone()
        cursor.execute(
            "SELECT id FROM conversation_messages WHERE conversation_id = %s "
            "AND is_internal = TRUE AND internal_kind = 'wiki' ORDER BY created_at DESC LIMIT 1",
            (CONVERSATION_ID,),
        )
        wiki_row = cursor.fetchone()
    if not welcome_row or not wiki_row:
        raise ValueError("Cannot identify existing welcome/wiki; no changes made")
    backup = bucket.blob(f"indexing-artifacts/{CONVERSATION_ID}/before-embedding-large-v1.json")
    if not backup.exists():
        backup.upload_from_string(json.dumps({"collection": collection, "chunks": chunks,
                                             "messages": original}, default=str),
                                  content_type="application/json", if_generation_match=0)
    logger.info("Validated %d PDF fragments and %d existing messages", len(chunks), len(original))
    already_large = all(
        r[2].get("_embedding_model") == TARGET_MODEL and len(json.loads(r[3])) == 3072
        for r in chunks
    )
    if not already_large:
        vectors = embed_texts([r[1] for r in chunks], model=TARGET_MODEL)
        refresh_vectors(settings.database_url, collection, chunks, vectors)
    logger.info("Re-embedded %d PDF fragments; source identities preserved", len(chunks))
    welcome, wiki = generate_derived(bucket, files[0], collection)
    refresh_messages(settings.database_url, original, welcome_row[0], wiki_row[0], welcome, wiki)
    result = {"conversation_id": CONVERSATION_ID, "embedding_model": TARGET_MODEL,
              "chat_model": settings.openai_chat_model, "chunks": len(chunks),
              "dimensions": 3072, "messages": len(original), "sources_preserved": True,
              "welcome_refreshed": True, "mindmap_refreshed": True, "wiki_refreshed": True}
    marker.upload_from_string(json.dumps(result), content_type="application/json",
                              if_generation_match=0)
    logger.info("REFRESH_VERIFIED %s", json.dumps(result))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
