from __future__ import annotations

import httpx
from pydantic_settings import BaseSettings, SettingsConfigDict

from src.infrastructure.llm.openai_compatible_client import OpenAICompatibleClient

_API_URL = "https://openrouter.ai/api/v1/chat/completions"
_DEFAULT_MODEL = "inclusionai/ling-3.0-flash-vl:free"


class OpenRouterSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    openrouter_api_key: str
    openrouter_model: str = _DEFAULT_MODEL


class OpenRouterLLMClient(OpenAICompatibleClient):
    """Клиент OpenRouter с настраиваемой моделью."""

    def __init__(
        self,
        client: httpx.AsyncClient | None = None,
        api_key: str | None = None,
        model: str | None = None,
        retries: int = 3,
        backoff_seconds: float = 5.0,
    ) -> None:
        resolved_api_key = api_key if api_key is not None else OpenRouterSettings().openrouter_api_key
        resolved_model = model if model is not None else OpenRouterSettings().openrouter_model
        super().__init__(
            api_url=_API_URL,
            api_key=resolved_api_key,
            model=resolved_model,
            client=client,
            retries=retries,
            backoff_seconds=backoff_seconds,
        )
