"""Optional real-model evaluation of a local fictional upload, with no production writes.

Run: OPENAI_API_KEY=... python python/evaluate_prompt_review.py --output /tmp/prompt-review.json
The only network calls made by the test are ordinary OpenAI generations. Retrieval uses
local deterministic fixture chunks; this checks prompt behavior, not embedding quality.
"""

import argparse
import json
import os
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "src"))

import shared.llm_instrument as instrument
from shared import describe, rag
from shared.chunkers import split_into_chunks
from shared.lang_detect import detect_language

TEXT = """Alder Dock is a fictional harbour. Mira keeps the mill ledger. Jan repairs the bridge.
A chest marked INDIGO-427 is sealed in the mill. Neither Jan nor Mira has opened it.
The bridge lost a plank in yesterday's storm. No one was hurt. Mira has the chest key.
The north tower is abandoned. The chest's contents are unknown. This is original test fiction."""


def actions(text, expected):
    found = re.findall(r"\[action:([^\]]+)\]", text)
    assert len(found) == expected, f"Expected {expected} actions, got {len(found)}"
    assert all("[action:" in line for line in text.splitlines() if "[action:" in line)
    assert len([line for line in text.splitlines() if "[action:" in line]) == 1
    assert all(int(n) == 1 for n in re.findall(r"\[source:(\d+)\]", text))
    return found


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not os.getenv("OPENAI_API_KEY"):
        raise SystemExit(
            "OPENAI_API_KEY is required for actual generation; no model calls were made."
        )
    os.environ.setdefault("OPENAI_CHAT_MODEL", "gpt-6.2-sol")
    os.environ["LLM_PROVIDER"] = "openai"
    instrument.log_prompt = lambda **kwargs: None  # The fixture never writes an application DB.
    cases = []
    with tempfile.TemporaryDirectory() as temporary:
        source = Path(temporary) / "Alder-Dock.txt"
        source.write_text(TEXT)
        chunks = split_into_chunks(source.name, TEXT, page_num=1)
        # Fixed in-memory retrieval, deliberately independent of the production vector DB.
        rag.query_chunks = lambda *a, **k: [
            dict(
                chunk_id=c.chunk_id,
                file_name=c.file_name,
                text=c.text,
                page=1,
                section=None,
                distance=0.1,
            )
            for c in chunks
        ]
        for code, name in [("pl", "Polski"), ("en", "English")]:
            welcome = describe.describe_documents(
                [{"file_name": source.name, "file_path": str(source), "text": source.read_text()}],
                [],
                language="en",
                user_language=code,
                file_metadata={source.name: {"page_count": 1}},
                file_names=[source.name],
            )["welcome_message"]
            actions(welcome, 10)
            assert detect_language(welcome) == code, "Welcome language mismatch"
            cases.append({"case": "upload_" + code, "output": welcome})
            old = (
                (
                    "Skrzynia pozostała zamknięta. [action:Otwórz skrzynię INDIGO-427 ✏️] "
                    "[action:Sprawdź most z Janem ✏️]"
                )
                if code == "pl"
                else (
                    "The chest remained sealed. [action:Open the INDIGO-427 chest ✏️] "
                    "[action:Inspect the bridge with Jan ✏️]"
                )
            )
            history = [
                {"role": "user", "content": "Begin the story"},
                {"role": "assistant", "content": old},
            ]
            prompts = (
                [
                    "Napisz nowy odcinek o oględzinach mostu. "
                    "Skrzynia zostaje zamknięta. Około 200 słów.",
                    "Wróć do niewybranego pomysłu ze skrzynią. "
                    "Mira przynosi klucz, ale jeszcze jej nie otwiera. Około 200 słów.",
                ]
                if code == "pl"
                else [
                    "Write a new 200-word episode inspecting the bridge. Leave the chest sealed.",
                    "Return to the unchosen chest idea. Mira brings the key "
                    "but does not open it yet. Write about 200 words.",
                ]
            )
            for i, question in enumerate(prompts):
                output = rag.answer_with_citations(
                    collection_name="local-fixture",
                    conversation_id="local-fixture",
                    question=question,
                    chat_history=history,
                    welcome_messages=[welcome],
                    wiki_message=TEXT,
                    conversation_language_code=code,
                    conversation_language_name=name,
                )["answer"]
                actions(output, 7)
                assert detect_language(output) == code, "Episode language mismatch"
                assert "[poem]" not in output
                assert not re.search(r"^-\s", output, re.M), "Dialogue rendered as Markdown list"
                cases.append(
                    {"case": f"episode_{code}_{i + 1}", "question": question, "output": output}
                )
                history += [
                    {"role": "user", "content": question},
                    {"role": "assistant", "content": output},
                ]
    args.output.write_text(
        json.dumps(
            {"model": os.environ["OPENAI_CHAT_MODEL"], "cases": cases}, ensure_ascii=False, indent=2
        )
    )
    print(f"Generated {len(cases)} local-fixture responses; review chronology in {args.output}")


if __name__ == "__main__":
    main()
