"""Exercise the complete answering chain without calling any paid model."""
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda
from PIL import Image

from shared import rag


def test_wiki_history_preserved_but_recent_images_are_not_attached(monkeypatch, tmp_path):
    monkeypatch.setenv('LLM_PROVIDER', 'openai')
    monkeypatch.setenv('OPENAI_CHAT_MODEL', 'gpt-6.2-sol')
    paths = []
    for i in range(5):
        path = tmp_path / f'image-{i}.png'
        Image.new('RGB', (12, 12), 'red').save(path)
        paths.append(str(path))
    captured = {}

    def model(prompt):
        captured['messages'] = prompt.to_messages()
        return AIMessage(content='CONTROL-ANSWER')

    def traced(*, chain, params, **kwargs):
        return chain.invoke(params).content, {}

    monkeypatch.setattr(rag, 'get_llm', lambda: RunnableLambda(model))
    monkeypatch.setattr(rag, 'query_chunks', lambda *args, **kwargs: [])
    monkeypatch.setattr(rag, 'traced_llm_call', traced)
    wiki = 'WIKI-CONTROL: Alder Dock belongs to Węgiełek, tag INDIGO-427.'
    history = 'Węgiełek obejrzał groblę. ' * 200 + 'EPISODE-END-CONTROL'
    result = rag.answer_with_citations(
        collection_name='test', conversation_id='test', question='Kontynuuj opowieść',
        wiki_message=wiki, chat_history=[{'role': 'assistant', 'content': history}],
        conversation_image_paths=paths, storage_dir=str(tmp_path),
        conversation_language_code='pl', conversation_language_name='Polski',
    )
    assert result['answer'] == 'CONTROL-ANSWER'
    messages = captured['messages']
    text = '\n'.join(m.content for m in messages if isinstance(m.content, str))
    assert wiki in text and 'EPISODE-END-CONTROL' in text
    assert not any(isinstance(m.content, list) and any(b.get('type') == 'image_url' for b in m.content) for m in messages)
