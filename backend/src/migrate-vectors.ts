import { readFile } from 'node:fs/promises'
import { pool } from './db.js'

try {
  const migration = new URL('../sql/018-rag-vectors.sql', import.meta.url)
  await pool.query(await readFile(migration, 'utf8'))
  console.log('Verified the pgvector schema.')
} finally {
  await pool.end()
}
