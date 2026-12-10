"""Safety checks for the scoped in-place PDF embedding migration."""
from contextlib import contextmanager
from unittest.mock import MagicMock, patch

import pytest

from refresh_document_index import (
    CONVERSATION_ID,
    refresh_messages,
    refresh_vectors,
    source_identity,
    validate_pdf_scope,
)
from shared.postgres_vectors import (
    EmbeddingModelChanged,
    PostgresVectorCollection,
    resolve_embedding_model,
)
from shared.vector_store import _embed_single_cached, collection_embedding_model


@pytest.mark.parametrize("dimensions,model", [
    (1536, "text-embedding-3-small"), (3072, "text-embedding-3-large"),
])
def test_legacy_index_keeps_its_semantic_space(dimensions, model):
    assert resolve_embedding_model(None, dimensions) == model


def test_unknown_legacy_dimensions_are_not_silently_reinterpreted():
    with pytest.raises(ValueError):
        resolve_embedding_model(None, 42)


def test_cache_separates_same_query_for_small_and_large_indexes():
    _embed_single_cached.cache_clear()
    with patch("shared.vector_store.embed_texts", side_effect=[[[1]], [[2]]]) as embed:
        assert _embed_single_cached("same query", "text-embedding-3-small") == (1,)
        assert _embed_single_cached("same query", "text-embedding-3-large") == (2,)
        assert _embed_single_cached("same query", "text-embedding-3-small") == (1,)
        assert embed.call_count == 2


def test_existing_chroma_index_uses_recorded_model():
    collection = MagicMock()
    collection.peek.return_value = {"metadatas": [{"_embedding_model": "legacy-model"}]}
    assert collection_embedding_model(collection) == "legacy-model"


def chunks():
    return [("original-source-id", "Original PDF passage", {
        "file_name": "Lalka prus.pdf", "conversation_id": CONVERSATION_ID,
        "page": 200, "chapter_name": "Original chapter",
    }, "[0.1,0.2]")]


def test_scope_rejects_an_image_or_another_book_before_any_write():
    book = [("Lalka prus.pdf", "stored.pdf", "key", {})]
    validate_pdf_scope(book, chunks())
    with pytest.raises(ValueError, match="another file"):
        validate_pdf_scope(book, [("image", "picture", {"file_name": "image.webp"}, "[]")])
    with pytest.raises(ValueError, match="exactly one"):
        validate_pdf_scope(book * 2, chunks())


def test_reembedding_does_not_change_citation_identity():
    before = chunks()
    after = [(cid, doc, {**meta, "_embedding_model": "text-embedding-3-large"}, "[9]")
             for cid, doc, meta, _ in before]
    assert source_identity(before) == source_identity(after)


def test_incomplete_embeddings_never_open_a_write_transaction():
    with patch("refresh_document_index._cursor") as cursor:
        with pytest.raises(ValueError, match="incomplete"):
            refresh_vectors("db", "book", chunks(), [])
        cursor.assert_not_called()


def test_index_changed_during_api_call_aborts_before_update():
    cursor = MagicMock()
    with patch("refresh_document_index._cursor") as ctx, \
         patch("refresh_document_index.read_chunks", return_value=[]), \
         patch("refresh_document_index.execute_values") as update:
        ctx.return_value.__enter__.return_value = cursor
        with pytest.raises(RuntimeError, match="Index changed"):
            refresh_vectors("db", "book", chunks(), [[0.0] * 3072])
        update.assert_not_called()


def test_only_vectors_and_model_metadata_are_written_in_one_transaction():
    before = chunks()
    after = [(cid, doc, {**meta, "_embedding_model": "text-embedding-3-large"},
              str([0.0] * 3072)) for cid, doc, meta, _ in before]
    with patch("refresh_document_index._cursor") as ctx, \
         patch("refresh_document_index.read_chunks", side_effect=[before, after]), \
         patch("refresh_document_index.execute_values") as update:
        ctx.return_value.__enter__.return_value = MagicMock()
        refresh_vectors("db", "book", before, [[0.0] * 3072])
        sql, rows = update.call_args.args[1:3]
        assert "SET embedding" in sql and "metadata =" in sql
        assert "document =" not in sql
        assert rows[0][0:2] == ("book", "original-source-id")
        assert "conversation_messages" not in sql


def test_episode_changes_during_generation_prevent_derived_updates():
    with patch("refresh_document_index._cursor") as ctx:
        cursor = ctx.return_value.__enter__.return_value
        cursor.fetchall.return_value = [("episode", "new user edit", {})]
        with pytest.raises(RuntimeError, match="Conversation changed"):
            refresh_messages("db", [("episode", "old", {})], "welcome", "wiki", "new", "new")
        assert all(not call.args[0].lstrip().startswith("UPDATE")
                   for call in cursor.execute.call_args_list)


def test_query_detects_refresh_that_committed_after_embedding():
    cursor = MagicMock()
    cursor.fetchone.return_value = (3072,)

    @contextmanager
    def fake_cursor(_):
        yield cursor

    with patch("shared.postgres_vectors._cursor", fake_cursor):
        with pytest.raises(EmbeddingModelChanged):
            PostgresVectorCollection("db", "book").query(
                query_embeddings=[[0.0] * 1536], n_results=1, include=["documents"]
            )
        assert all("ORDER BY distance" not in call.args[0]
                   for call in cursor.execute.call_args_list)
