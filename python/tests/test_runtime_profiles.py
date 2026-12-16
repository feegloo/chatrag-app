"""API contract tests also run inside the minimal image without test packages."""

import os
import subprocess
import sys
import textwrap
import unittest
from pathlib import Path


class RuntimeProfileTests(unittest.TestCase):
    def test_api_without_document_importers_or_embedded_vector_database(self):
        probe = textwrap.dedent('''
            import importlib.abc
            import json
            import sys
            import tempfile
            from pathlib import Path
            from unittest.mock import patch

            forbidden = {'chromadb', 'onnxruntime', 'pandas', 'docx2txt', 'pptx', 'openpyxl', 'langchain_community'}
            class WithoutIndexingPackages(importlib.abc.MetaPathFinder):
                def find_spec(self, fullname, path=None, target=None):
                    if fullname.split('.')[0] in forbidden or fullname.startswith(('opentelemetry.exporter.', 'opentelemetry.instrumentation.')) or fullname == 'shared.indexing':
                        raise ModuleNotFoundError(fullname)
            sys.meta_path.insert(0, WithoutIndexingPackages())
            import server
            from fastapi.testclient import TestClient
            from shared import vector_store
            from shared.postgres_vectors import PostgresVectorClient
            assert isinstance(vector_store.get_client(), PostgresVectorClient)
            assert 'shared.chunkers' not in sys.modules
            assert 'shared.indexing' not in sys.modules
            with TestClient(server.app) as client:
                assert client.get('/health').json() == {'status': 'ok'}
                payload = {'conversation_id':'offline', 'collection_name':'offline', 'file_paths':[]}
                for endpoint in ('/index', '/index-stream'):
                    assert client.post(endpoint, json=payload).status_code == 503
            # Chapters loaded from saved artifacts still reach the answer context.
            from shared.chapter_context import extract_chapter_context
            with tempfile.TemporaryDirectory() as directory:
                from shared.chapters import ChapterInfo, chapters_to_serializable
                chapter = ChapterInfo(number=1, title='Rozdzial kontrolny', start_page=1, end_page=1)
                chapter.text = 'Wokulski i Rzecki rozmawiaja w sklepie.'
                Path(directory, '_chapters.json').write_text(json.dumps({'book.pdf':chapters_to_serializable([chapter])}))
                assert 'Wokulski' in extract_chapter_context(directory, [{'file_name':'book.pdf','chapter_number':1}])
                # PDF covers and character references must not pull in pandas.
                import pymupdf
                from shared.image_gen import _validate_reference_paths
                pdf_path = Path(directory, 'cover.pdf')
                with pymupdf.open() as pdf:
                    pdf.new_page().insert_text((30,30), 'Offline reference')
                    pdf.save(pdf_path)
                refs = _validate_reference_paths([str(pdf_path)])
                assert len(refs) == 1 and refs[0].is_file()
            # URL uploads retain their real chunker despite PDF-only imports being absent.
            from shared.chunkers import split_into_chunks
            assert split_into_chunks('https://example.test', 'A useful web document. ' * 200)
            assert not forbidden.intersection(sys.modules)
            assert 'shared.indexing' not in sys.modules
            print('LEAN_RUNTIME_CONTRACT_OK')
        ''')
        root = Path(__file__).resolve().parents[1]
        source = os.environ.get('PYTHON_PROJECT_ROOT', str(root))
        env = os.environ | {
            'PYTHONPATH': str(Path(source) / 'src'),
            'CHATRAG_RUNTIME_ROLE': 'api',
            'VECTOR_BACKEND': 'postgres',
            'OPENAI_API_KEY': 'offline-test',
            'DATABASE_URL': 'postgresql://offline:offline@127.0.0.1:1/offline',
            'OTEL_ENABLED': 'false',
            'OTEL_SDK_DISABLED': 'true',
            'SENTRY_DSN': '',
        }
        completed = subprocess.run(
            [sys.executable, '-c', probe], capture_output=True, text=True, env=env, timeout=90,
        )
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertIn('LEAN_RUNTIME_CONTRACT_OK', completed.stdout)


if __name__ == '__main__':
    unittest.main()
