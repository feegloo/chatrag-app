CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS rag_vectors (
    collection_name text NOT NULL,
    chunk_id text NOT NULL,
    document text NOT NULL,
    embedding vector NOT NULL,
    metadata jsonb NOT NULL,
    PRIMARY KEY (collection_name, chunk_id)
);
