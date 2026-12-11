"""Images are real multimodal inputs, scoped to local conversation storage."""

import base64
import io

from langchain_core.prompts import ChatPromptTemplate
from PIL import Image

from shared.conversation_images import prepare_conversation_images, with_conversation_images


def make_image(path, color="red", size=(20, 20)):
    Image.new("RGB", size, color).save(path)
    return str(path)


def test_latest_three_images_and_wiki_reach_model_together(tmp_path):
    paths = [make_image(tmp_path / f"{i}.png") for i in range(5)]
    blocks = prepare_conversation_images(paths, tmp_path)
    assert len(blocks) == 3
    prompt = ChatPromptTemplate.from_messages(
        [("system", "Wiki: {wiki_message}"), ("human", "{question}")]
    )
    messages = with_conversation_images(
        prompt.format_messages(
            wiki_message="INDIGO-427: Węgiełek knows Alder Dock", question="Continue the episode"
        ),
        blocks,
    )
    # Invoke the same final prompt representation used by the answering pipeline.
    delivered = ChatPromptTemplate.from_messages(messages).invoke({}).to_messages()
    assert "INDIGO-427" in delivered[0].content
    assert delivered[-2].content == "Continue the episode"
    images = [b for b in delivered[-1].content if b["type"] == "image_url"]
    assert len(images) == 3
    assert all(b["image_url"]["url"].startswith("data:image/jpeg;base64,") for b in images)


def test_namespace_escape_and_missing_images_are_skipped(tmp_path):
    directory = tmp_path / "conversation"
    directory.mkdir()
    outside = make_image(tmp_path / "other.png")
    inside = make_image(directory / "own.png")
    assert (
        len(
            prepare_conversation_images(
                [outside, inside, str(directory / "missing.png")], directory
            )
        )
        == 1
    )
    assert prepare_conversation_images([outside], None) == []


def test_dimensions_are_bounded_and_invalid_files_do_not_break_answers(tmp_path):
    large = make_image(tmp_path / "large.png", size=(2000, 1000))
    bad = tmp_path / "invalid.png"
    bad.write_text("not an image")
    blocks = prepare_conversation_images([large, str(bad)], tmp_path)
    assert len(blocks) == 1
    data = base64.b64decode(blocks[0]["image_url"]["url"].split(",")[1])
    with Image.open(io.BytesIO(data)) as decoded:
        assert decoded.size == (1024, 512)


def test_no_images_keeps_original_prompt():
    messages = ["sentinel"]
    assert with_conversation_images(messages, []) is messages
