"""One-shot metadata-only repair for the existing Lalka PDF, never re-embedding it."""

import hashlib
import json
import os
import tempfile
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

from google.cloud import storage
from psycopg2.extras import Json, execute_batch

from shared.chapter_context import extract_chapter_context
from shared.chapters import chapters_to_serializable, detect_chapters, enrich_chunk_chapter
from shared.postgres_vectors import _cursor

CONVERSATION = "7oGhclnz27qE0gwf"
PREFIX = f"indexing-artifacts/{CONVERSATION}/"


def read_rows(cur, collection, lock=False):
    cur.execute(
        "SELECT chunk_id, document, metadata, md5(embedding::text) FROM rag_vectors "
        "WHERE collection_name=%s ORDER BY chunk_id" + (" FOR UPDATE" if lock else ""),
        (collection,),
    )
    return cur.fetchall()


def identity(rows):
    return [(cid, text, digest) for cid, text, _, digest in rows]


def main():
    database_url = os.environ["DATABASE_URL"]
    bucket = storage.Client().bucket(os.environ["GCS_BUCKET"])
    with _cursor(database_url) as cur:
        cur.execute("SELECT vector_collection_name FROM conversations WHERE id=%s", (CONVERSATION,))
        found = cur.fetchone()
        if not found or found[0] != f"conversation_{CONVERSATION}":
            raise ValueError("Unexpected collection, refusing repair")
        collection = found[0]
        cur.execute(
            "SELECT original_name, stored_name, storage_key FROM uploaded_files "
            "WHERE conversation_id=%s",
            (CONVERSATION,),
        )
        files = cur.fetchall()
        if len(files) != 1 or "lalka" not in files[0][0].lower():
            raise ValueError("Expected exactly one Lalka PDF")
        before = read_rows(cur, collection)
    original, stored, key = files[0]
    if len(before) != 1410:
        raise ValueError(f"Index changed: expected 1410 rows, got {len(before)}")
    if any(m.get("file_name") not in {original, stored} for _, _, m, _ in before):
        raise ValueError("Unexpected file in collection")
    with tempfile.TemporaryDirectory() as temporary:
        directory = Path(temporary)
        pdf = directory / "Lalka.pdf"
        bucket.blob(key).download_to_filename(str(pdf))
        chapters = detect_chapters(str(pdf))
        if len(chapters) != 39 or chapters[4].start_page != 25 or chapters[20].start_page != 227:
            raise ValueError("PDF chapter regression failed; no changes made")
        metadata = []
        counts = Counter()
        for cid, text, previous, _ in before:
            chunk = SimpleNamespace(page=previous.get("page"), text=text, metadata=dict(previous))
            enrich_chunk_chapter(chunk, chapters)
            if "chapter_number" in chunk.metadata:
                counts[chunk.metadata["chapter_number"]] += 1
            metadata.append((Json(chunk.metadata), collection, cid))
        if len(counts) != 39 or sum(counts.values()) < 1350:
            raise ValueError(f"Incomplete chapter assignment: {dict(counts)}")
        artifact = {
            name: chapters_to_serializable(chapters)
            for name in {m["file_name"] for _, _, m, _ in before}
        }
        chapter_path = directory / "_chapters.json"
        chapter_path.write_text(json.dumps(artifact, ensure_ascii=False), encoding="utf-8")
        sample = next((row for row in metadata if row[0].adapted.get("chapter_number") == 5), None)
        sample_meta = sample[0].adapted
        context = extract_chapter_context(directory, [sample_meta])
        if chapters[4].text not in context or chapters[5].start_anchor in context:
            raise ValueError("Chapter prompt context smoke test failed")
        blob = bucket.blob(PREFIX + "_chapters.json")
        old = blob.download_as_bytes() if blob.exists() else None
        backup = bucket.blob(PREFIX + "_chapters.before-roman-v1.json")
        if old is not None and not backup.exists():
            backup.upload_from_string(
                old, content_type="application/json", if_generation_match=0
            )
        generation = int(blob.generation or 0)
        written = None
        try:
            with _cursor(database_url) as cur:
                cur.execute("SET LOCAL statement_timeout = '120s'")
                cur.execute("SELECT id FROM conversations WHERE id=%s FOR UPDATE", (CONVERSATION,))
                current = read_rows(cur, collection, lock=True)
                if current != before:
                    raise RuntimeError("Index changed during detection; refusing stale write")
                blob.upload_from_filename(
                    str(chapter_path),
                    content_type="application/json",
                    if_generation_match=generation,
                )
                written = int(blob.generation)
                execute_batch(
                    cur,
                    "UPDATE rag_vectors SET metadata=%s WHERE collection_name=%s AND chunk_id=%s",
                    metadata,
                    page_size=32,
                )
                after = read_rows(cur, collection)
                if identity(after) != identity(before):
                    raise RuntimeError("IDs, text or embeddings changed; rolling back")
                cur.execute(
                    "SELECT count(*), count(DISTINCT metadata->>'chapter_number') "
                    "FROM rag_vectors WHERE collection_name=%s "
                    "AND metadata ? 'chapter_number'",
                    (collection,),
                )
                assigned, distinct = cur.fetchone()
                if assigned != sum(counts.values()) or distinct != 39:
                    raise RuntimeError("Persisted metadata verification failed")
        except Exception:
            if written is not None:
                if old is None:
                    blob.delete(if_generation_match=written)
                else:
                    blob.upload_from_string(
                        old, content_type="application/json", if_generation_match=written
                    )
            raise
        report = {
            "conversation": CONVERSATION,
            "rows": len(before),
            "assigned": assigned,
            "numbered_chapters": 38,
            "appendices": 1,
            "distinct_sections": distinct,
            "chapter_5_pages": [25, 33],
            "volume_2_first_page": 227,
            "ids_text_and_embeddings_unchanged": True,
            "chapter_5_context_characters": len(context),
            "chapter_context_smoke_test": "passed",
            "pdf_sha256": hashlib.sha256(pdf.read_bytes()).hexdigest(),
        }
        bucket.blob(PREFIX + "chapter-repair-v1.json").upload_from_string(
            json.dumps(report, indent=2), content_type="application/json"
        )
        print(json.dumps(report), flush=True)


if __name__ == "__main__":
    main()
