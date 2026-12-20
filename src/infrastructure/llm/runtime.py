from typing import Literal
from urllib.parse import urlsplit
from pydantic_settings import BaseSettings, SettingsConfigDict


class RuntimeSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", env_prefix="NEUROGUIDE_")
    mode: Literal["local", "prototype", "offline"] = "local"
    local_llm_url: str = "http://127.0.0.1:11434/v1/chat/completions"
    local_llm_model: str = ""
    prototype_provider: Literal['openai', 'openrouter'] = 'openai'
    prototype_rerank: bool = False


def build_llm(settings: RuntimeSettings):
    if settings.mode == "local" and settings.local_llm_model:
        from src.infrastructure.llm.openai_compatible_client import OpenAICompatibleClient
        parsed = urlsplit(settings.local_llm_url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError("Invalid local LLM endpoint")
        return OpenAICompatibleClient(settings.local_llm_url, "local", settings.local_llm_model)
    if settings.mode == "prototype":
        if settings.prototype_provider == 'openrouter':
            from src.infrastructure.llm.openrouter_llm import OpenRouterLLMClient
            return OpenRouterLLMClient()
        from src.infrastructure.llm.openai_llm import OpenAIClient, OpenAISettings
        from pydantic import ValidationError
        try:
            config = OpenAISettings()
            if config.openai_api_key:
                return OpenAIClient(api_key=config.openai_api_key, model=config.openai_model)
        except ValidationError:
            pass
    return None
