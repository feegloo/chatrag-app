"""Verify real image endpoint wiring with fake generators, without paid API calls."""
import asyncio
import json

from shared import image_gen
from src import server


def test_prompt_builder_records_only_depicted_characters(monkeypatch):
    monkeypatch.setattr(image_gen, 'OpenAI', lambda **kw: object())
    monkeypatch.setattr(image_gen, 'traced_openai_call', lambda **kw: (
        json.dumps({'prompt': 'Wokulski on a ship', 'title': 'Wokulski na statku',
                    'source_indices': [], 'characters': ['Wokulski']}), {}))
    result = image_gen.build_image_prompt('Wokulski na statku')
    assert result['characters'] == ['Wokulski']


def setup_generator(monkeypatch, captured):
    monkeypatch.setattr(server, 'build_image_prompt', lambda **kw: {
        'prompt': 'New scene on horseback', 'title': 'Wokulski i Wąsowska',
        'source_indices': [], 'characters': ['Wokulski', 'Wąsowska'],
    })
    def blocking(**kwargs):
        captured.update(kwargs)
        return {'file_name': 'generated-control.png'}
    def streaming(**kwargs):
        captured.update(kwargs)
        yield {'type': 'completed', 'file_name': 'generated-control.png'}
    monkeypatch.setattr(server, 'generate_image', blocking)
    monkeypatch.setattr(server, 'generate_image_streaming', streaming)


def request(tmp_path):
    return server.GenerateImageRequest(
        question='Wokulski i Wąsowska na koniach', storage_dir=str(tmp_path),
        reference_image_paths=['/storage/wokulski.png', '/storage/wasowska.png'],
        reference_image_instruction='Reference 1: Wokulski. Reference 2: Wąsowska. Preserve facial identity.',
    )


def test_blocking_generator_gets_actual_references_and_identity_instruction(monkeypatch, tmp_path):
    captured = {}
    setup_generator(monkeypatch, captured)
    req = request(tmp_path)
    result = asyncio.run(server.generate_image_endpoint(req))
    assert captured['reference_image_paths'] == req.reference_image_paths
    assert req.reference_image_instruction in captured['prompt']
    assert result['characters'] == ['Wokulski', 'Wąsowska']
    assert result['image_prompt'] == 'New scene on horseback'  # no recursively growing old prompts


def test_streaming_generator_gets_the_same_references_and_instruction(monkeypatch, tmp_path):
    captured = {}
    setup_generator(monkeypatch, captured)
    req = request(tmp_path)
    async def consume():
        response = await server.generate_image_stream_endpoint(req)
        chunks = [c async for c in response.body_iterator]
        return [json.loads(c) for c in chunks]
    events = asyncio.run(consume())
    assert captured['reference_image_paths'] == req.reference_image_paths
    assert req.reference_image_instruction in captured['prompt']
    assert events[-1]['data']['characters'] == ['Wokulski', 'Wąsowska']


def test_required_reference_is_never_silently_discarded(monkeypatch, tmp_path):
    import pytest
    monkeypatch.setattr(image_gen, 'OpenAI', lambda **kw: object())
    with pytest.raises(ValueError, match='required character reference'):
        image_gen.generate_image('scene', str(tmp_path), reference_image_paths=[str(tmp_path / 'missing.png')],
                                 strict_reference_images=True)
