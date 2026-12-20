from pydantic import Field, SecretStr
from src.infrastructure.llm.runtime import RuntimeSettings


class WebSettings(RuntimeSettings):
    admin_token: SecretStr = SecretStr("")
    editor_token: SecretStr = SecretStr("")
    request_timeout: float = Field(default=45, ge=1, le=120)
    max_concurrent: int = Field(default=2, ge=1, le=8)
    rate_per_minute: int = Field(default=12, ge=1, le=120)
    secure_cookies: bool = True
    retention_days: int = Field(default=30, ge=1, le=365)
