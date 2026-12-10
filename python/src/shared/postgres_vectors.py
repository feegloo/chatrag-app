"""Persistent vector collections for the Cloud Run deployment."""

from contextlib import contextmanager

import psycopg2
from psycopg2.extras import Json, execute_values


@contextmanager
def _cursor(database_url):
    connection = psycopg2.connect(database_url, connect_timeout=10)
    try:
        with connection, connection.cursor() as cursor:
            yield cursor
    finally:
        connection.close()


class EmbeddingModelChanged(RuntimeError):
    """An atomic index refresh committed while a query was being embedded."""


def resolve_embedding_model(model, dimensions):
    if model:
        return model
    legacy = {1536: "text-embedding-3-small", 3072: "text-embedding-3-large"}
    if dimensions not in legacy:
        raise ValueError(f"Unknown legacy embedding dimensions: {dimensions}")
    return legacy[dimensions]


class PostgresVectorClient:
    def __init__(self, database_url):
        self.database_url = database_url

    def get_or_create_collection(self, name):
        return PostgresVectorCollection(self.database_url, name)

    def delete_collection(self, name):
        with _cursor(self.database_url) as cursor:
            cursor.execute("DELETE FROM rag_vectors WHERE collection_name = %s", (name,))


class PostgresVectorCollection:
    def __init__(self, database_url, name):
        self.database_url = database_url
        self.name = name

    def embedding_model(self):
        with _cursor(self.database_url) as cursor:
            cursor.execute(
                """SELECT DISTINCT metadata->>'_embedding_model', vector_dims(embedding)
                   FROM rag_vectors WHERE collection_name = %s""", (self.name,)
            )
            models = {resolve_embedding_model(model, dims) for model, dims in cursor.fetchall()}
            if len(models) > 1:
                raise ValueError("Collection contains incompatible embedding models")
            return next(iter(models), None)

    def count(self):
        with _cursor(self.database_url) as cursor:
            cursor.execute(
                "SELECT count(*) FROM rag_vectors WHERE collection_name = %s", (self.name,)
            )
            return cursor.fetchone()[0]

    def upsert(self, *, ids, documents, embeddings, metadatas):
        rows = [
            (self.name, chunk_id, document, str(embedding), Json(metadata))
            for chunk_id, document, embedding, metadata in zip(
                ids, documents, embeddings, metadatas, strict=True
            )
        ]
        if not rows:
            return
        with _cursor(self.database_url) as cursor:
            execute_values(
                cursor,
                """
                INSERT INTO rag_vectors (collection_name, chunk_id, document, embedding, metadata)
                VALUES %s
                ON CONFLICT (collection_name, chunk_id) DO UPDATE SET
                    document = EXCLUDED.document,
                    embedding = EXCLUDED.embedding,
                    metadata = EXCLUDED.metadata
                """,
                rows,
                template="(%s, %s, %s, %s::vector, %s)",
            )

    def get(self, *, ids, include):
        with _cursor(self.database_url) as cursor:
            cursor.execute(
                """
                SELECT chunk_id, document, metadata, embedding::text, NULL
                FROM rag_vectors WHERE collection_name = %s AND chunk_id = ANY(%s)
                """,
                (self.name, ids),
            )
            return self._result(cursor.fetchall(), include)

    def query(self, *, query_embeddings, n_results, include):
        result = {field: [] for field in ("ids", *include)}
        with _cursor(self.database_url) as cursor:
            cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            for embedding in query_embeddings:
                cursor.execute(
                    "SELECT vector_dims(embedding) FROM rag_vectors "
                    "WHERE collection_name = %s LIMIT 1", (self.name,)
                )
                sample = cursor.fetchone()
                if sample and sample[0] != len(embedding):
                    raise EmbeddingModelChanged("Retry query using the refreshed index model")
                cursor.execute(
                    """
                    SELECT chunk_id, document, metadata, embedding::text,
                           power(embedding <-> %s::vector, 2) AS distance
                    FROM rag_vectors
                    WHERE collection_name = %s
                    ORDER BY distance, chunk_id
                    LIMIT %s
                    """,
                    (str(embedding), self.name, n_results),
                )
                for field, values in self._result(cursor.fetchall(), include).items():
                    result[field].append(values)
        return result

    @staticmethod
    def _result(rows, include):
        result = {"ids": [row[0] for row in rows]}
        if "documents" in include:
            result["documents"] = [row[1] for row in rows]
        if "metadatas" in include:
            result["metadatas"] = [row[2] for row in rows]
        if "embeddings" in include:
            result["embeddings"] = [
                [float(value) for value in row[3][1:-1].split(",")] for row in rows
            ]
        if "distances" in include:
            result["distances"] = [row[4] for row in rows]
        return result
