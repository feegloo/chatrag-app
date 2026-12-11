"""Bounded local image attachments for ordinary conversation answers."""

import base64
import io
import logging
from pathlib import Path

from langchain_core.messages import HumanMessage
from PIL import Image, ImageOps

MAX_CONVERSATION_IMAGES = 3
IMAGE_TOKEN_RESERVE = 8192
logger = logging.getLogger(__name__)


def prepare_conversation_images(paths, storage_dir):
    """Only load files already resolved by the authenticated backend in its namespace."""
    if not paths or not storage_dir:
        return []
    root = Path(storage_dir).resolve()
    blocks = []
    seen = set()
    for value in paths[-MAX_CONVERSATION_IMAGES:]:
        path = Path(value).resolve()
        if path in seen or not path.is_relative_to(root):
            continue
        seen.add(path)
        try:
            if path.stat().st_size > 12 * 1024 * 1024:
                continue
            with Image.open(path) as source:
                if source.width * source.height > 25_000_000:
                    continue
                image = ImageOps.exif_transpose(source).convert("RGB")
                image.thumbnail((1024, 1024))
                output = io.BytesIO()
                image.save(output, format="JPEG", quality=85)
            blocks.append(
                {
                    "type": "image_url",
                    "image_url": {
                        "url": "data:image/jpeg;base64,"
                        + base64.b64encode(output.getvalue()).decode(),
                        "detail": "high",
                    },
                }
            )
        except (OSError, ValueError, Image.DecompressionBombError):
            logger.warning("Could not prepare conversation image %s", path.name)
    return blocks


def with_conversation_images(messages, blocks):
    if not blocks:
        return messages
    return [
        *messages,
        HumanMessage(
            content=[
                {
                    "type": "text",
                    "text": "The following are the most recent images in this conversation, "
                    "oldest to newest. Use them as visual context together with the "
                    "conversation wiki and history.",
                },
                *blocks[:MAX_CONVERSATION_IMAGES],
            ]
        ),
    ]
