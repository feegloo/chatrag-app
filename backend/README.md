apply migration.sql

```
docker exec -i chatrag-postgres psql -U chatrag -d chatrag < backend/sql/migration.sql
```

recreate db:

```
docker exec chatrag-postgres dropdb -U chatrag chatrag && \
docker exec chatrag-postgres createdb -U chatrag chatrag && \
docker exec -i chatrag-postgres psql -U chatrag -d chatrag < backend/sql/schema.sql
```

Vector search uses the same PostgreSQL database through the `vector` extension.
Initialize it with `backend/sql/018-rag-vectors.sql` after the main schema.
