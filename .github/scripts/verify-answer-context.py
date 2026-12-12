"""Read existing Lalka context and exercise the final multimodal chain with no AI API call."""
import json
import sys

sys.path.insert(0, '/app/python/src')
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda
from shared import rag
from shared.context_budget import count_tokens, get_context_limits
from shared.config import get_settings

with open(sys.argv[1]) as source:
    data = json.load(source)
captured = {}


def model(prompt):
    captured['messages'] = prompt.to_messages()
    return AIMessage(content='CONTEXT-CHECK-PASSED')


def traced(*, chain, params, **kwargs):
    return chain.invoke(params).content, {}


rag.get_llm = lambda: RunnableLambda(model)
rag.query_chunks = lambda *args, **kwargs: []
rag.traced_llm_call = traced
rag.answer_with_citations(
    collection_name='verification-no-retrieval', conversation_id='7oGhclnz27qE0gwf',
    question='Kontynuuj opowieść', wiki_message=data['wiki'], chat_history=data['history'],
    conversation_image_paths=data['paths'], storage_dir=data['storage_dir'],
    conversation_language_code='pl', conversation_language_name='Polski',
)
messages = captured['messages']
text = '\n'.join(m.content for m in messages if isinstance(m.content, str))
images = sum(sum(b.get('type') == 'image_url' for b in m.content)
             for m in messages if isinstance(m.content, list))
assert data['wiki'] in text, 'Wiki did not reach the model'
assert messages[0].content.startswith('Odpowiadasz'), 'Polish system prompt not selected'
assert images == 3, 'Three actual image inputs did not reach the model'
limits = get_context_limits()
assert limits.prompt_tokens == 850_000 and limits.history_tokens == 650_000
print(json.dumps({'model': get_settings().openai_chat_model, 'wiki_in_model_input': True, 'wiki_characters': len(data['wiki']),
                  'actual_images_in_model_input': images, 'history_messages': len(data['history']),
                  'input_text_tokens': count_tokens(text), 'prompt_budget': limits.prompt_tokens,
                  'history_budget': limits.history_tokens, 'system_prompt_language': 'pl', 'system_prompt_tokens': count_tokens(messages[0].content), 'paid_model_requests': 0}))
