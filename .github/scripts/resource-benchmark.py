"""Offline resource test in production images. Network, DB and paid APIs disabled."""
import base64
import json
import logging
import os
from pathlib import Path
import resource
import subprocess
import sys
import time
from unittest.mock import patch

sys.path.insert(0, '/app/python/src')
logging.basicConfig(level=logging.ERROR)
started = time.monotonic()
mode = sys.argv[1]
result = {'mode': mode, 'remoteApis': 'mocked; network disabled', 'database': 'not used'}

def measured(name, fn):
    begin = time.monotonic()
    value = fn()
    result[name] = {'seconds': round(time.monotonic() - begin, 2), 'result': value}

if mode == 'application':
    # Same heavy imports as the resident FastAPI process, plus the real Node app.
    import server  # noqa: F401
    node_log = open('/tmp/node.log', 'w')
    node = subprocess.Popen(['node', 'dist/index.js'], cwd='/app/backend', stdout=node_log, stderr=node_log)
    try:
        import urllib.request
        for _ in range(90):
            try:
                with urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=2) as response:
                    assert response.status == 200
                    break
            except Exception:
                assert node.poll() is None, Path('/tmp/node.log').read_text()[-3000:]
                time.sleep(1)
        else:
            raise RuntimeError('Node did not become healthy')
        result['healthyAfterSeconds'] = round(time.monotonic() - started, 2)
        from PIL import Image
        from shared.image_gen import _validate_reference_paths
        paths = []
        for i in range(4):
            path = Path(f'/tmp/reference-{i}.png')
            Image.effect_noise((1536, 1024), 80).convert('RGB').save(path)
            paths.append(str(path))
        def image_payload():
            normalized = _validate_reference_paths(paths)
            assert len(normalized) == 4
            payloads = [base64.b64encode(p.read_bytes()) for p in normalized]
            return {'references': len(payloads), 'encodedBytes': sum(map(len, payloads))}
        measured('imagePreprocessing', image_payload)
        # Exercise a large text prompt without downloading tokenizer data.
        from shared.chunkers import split_into_chunks
        text = ('Wokulski i Rzecki rozmawiają o przyszłości sklepu. ' * 50_000)
        measured('largeTextChunking', lambda: len(split_into_chunks('context.txt', text)))
        if os.getenv('RESOURCE_STRESS') == 'true':
            from concurrent.futures import ThreadPoolExecutor
            from langchain_core.messages import AIMessage
            from langchain_core.runnables import RunnableLambda
            from shared import rag

            def fake_model(prompt):
                rendered = str(prompt.to_messages())
                assert 'STRESS_SOURCE_MARKER' in rendered
                assert 'STRESS_WIKI_MARKER' in rendered
                return AIMessage(content='STRESS_OK [1]')

            def traced(*, chain, params, **kwargs):
                return chain.invoke(params).content, {}

            rag.get_llm = lambda: RunnableLambda(fake_model)
            rag.traced_llm_call = traced
            rag.query_chunks = lambda *a, **k: [{'chunk_id':'stress-1','file_name':'book.pdf',
                'text':'STRESS_SOURCE_MARKER '+('Text from the book. ' * 100),
                'distance':0.1,'page':25,'section':'Chapter V'}]
            history = [{'role':'assistant' if i % 2 else 'user',
                'content':f'Episode {i}: '+('Wokulski i Rzecki rozmawiają o przyszłości sklepu. ' * 550)}
                for i in range(100)]

            def answer_stress():
                output = rag.answer_with_citations(collection_name='offline',
                    conversation_id='offline-stress', question='Kontynuuj opowieść',
                    chat_history=history, wiki_message='STRESS_WIKI_MARKER '+('Wiedza o postaciach. '*500),
                    conversation_language_code='pl', conversation_language_name='Polski')
                assert 'STRESS_OK' in output['answer']
                return True

            def concurrent_stress():
                # Account for an upload near Cloud Run's HTTP/1 request limit.
                upload_buffer = os.urandom(32 * 1024 * 1024)
                with ThreadPoolExecutor(max_workers=3) as pool:
                    futures = [pool.submit(answer_stress), pool.submit(answer_stress), pool.submit(image_payload)]
                    return {'results':[f.result() for f in futures], 'uploadBytes':len(upload_buffer)}

            measured('concurrentLongContextAndImages', concurrent_stress)
    finally:
        node.terminate()
        node.wait(timeout=15)
else:
    import pymupdf as fitz
    from shared import extractors, streaming_pdf
    from shared.chunkers import split_into_chunks
    from shared.chapters import detect_chapters
    source = fitz.open('/fixtures/Lalka-prus.pdf')
    book = fitz.open()
    book.insert_pdf(source)
    book.insert_pdf(source, from_page=0, to_page=29)
    assert len(book) == 500
    book.save('/tmp/lalka-500.pdf')
    book.close()
    source.close()
    measured('chapterDetection', lambda: len(detect_chapters('/fixtures/Lalka-prus.pdf')))
    assert result['chapterDetection']['result'] == 39
    counts = {'pages': 0, 'chunks': 0}
    def ready(page):
        assert page.source != 'failed', page.error
        counts['pages'] += 1
        counts['chunks'] += len(split_into_chunks('lalka-500.pdf', page.text, page_num=page.page_nr))
    def fake_vision(*args, **kwargs):
        return 'Offline OCR fixture: Alicja odczytuje dokument kontrolny. ' * 20
    # Actual rendering and preprocessing; only the paid Vision response is mocked.
    with patch.object(extractors, '_vision_extract_or_describe', fake_vision), patch.object(extractors, '_get_local_ocr_pages', return_value=None):
        measured('nativePdf500', lambda: streaming_pdf.process_pdf_streaming('/tmp/lalka-500.pdf', conversation_id='offline-benchmark', on_page_ready=ready).total_pages)
        assert counts['pages'] == 500
        result['nativeCounts'] = dict(counts)
        # 500 image-only A4 pages exercise the actual fallback renderer concurrently.
        scans = fitz.open()
        for i in range(500):
            page = scans.new_page(width=595, height=842)
            page.draw_rect(fitz.Rect(20, 20, 575, 822), color=(0.1, 0.1, 0.1))
        scans.save('/tmp/scanned-500.pdf')
        scans.close()
        counts.update(pages=0, chunks=0)
        measured('scannedPdf500', lambda: streaming_pdf.process_pdf_streaming('/tmp/scanned-500.pdf', conversation_id='offline-benchmark', on_page_ready=ready).total_pages)
        assert counts['pages'] == 500
        result['scanCounts'] = dict(counts)

result['totalSeconds'] = round(time.monotonic() - started, 2)
result['pythonMaxRssMiB'] = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)
for path in ('/sys/fs/cgroup/memory.peak', '/sys/fs/cgroup/memory.max', '/sys/fs/cgroup/cpu.max'):
    if Path(path).exists():
        result[Path(path).name] = Path(path).read_text().strip()
print('BENCHMARK_RESULT=' + json.dumps(result))
