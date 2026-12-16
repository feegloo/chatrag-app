import os
from unittest.mock import patch

from shared.config import get_settings


class TestGetSettings:
    def test_defaults(self):
        with patch.dict(os.environ, {}, clear=True):
            settings = get_settings()
            assert settings.vector_backend == "postgres"
            assert settings.openai_embedding_model == "text-embedding-3-large"

    def test_custom_models(self):
        with patch.dict(
            os.environ,
            {
                "OPENAI_CHAT_MODEL": "gpt-4",
            },
            clear=True,
        ):
            settings = get_settings()
            assert settings.openai_chat_model == "gpt-4"


    def test_retired_chroma_environment_cannot_select_an_ephemeral_index(self):
        with patch.dict(os.environ, {'CHROMA_MODE': 'local'}, clear=True):
            assert get_settings().vector_backend == 'postgres'
