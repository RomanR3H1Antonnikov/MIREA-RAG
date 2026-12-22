import re
from pydantic import Field, SecretStr, model_validator
from src.infrastructure.llm.runtime import RuntimeSettings


class WebSettings(RuntimeSettings):
    admin_token: SecretStr = SecretStr("")
    editor_token: SecretStr = SecretStr("")
    @model_validator(mode="after")
    def validate_staff_keys(self):
        keys = [v.get_secret_value() for v in (self.admin_token, self.editor_token) if v.get_secret_value()]
        if len(set(keys)) != len(keys) or any(
            len(set(k)) < 12 or not re.fullmatch(r"[a-zA-Z0-9_-]{32,128}", k) for k in keys
        ):
            raise ValueError("Use distinct random URL-safe staff keys of at least 32 characters")
        return self

    request_timeout: float = Field(default=45, ge=1, le=120)
    max_concurrent: int = Field(default=2, ge=1, le=8)
    rate_per_minute: int = Field(default=12, ge=1, le=120)
    secure_cookies: bool = True
    retention_days: int = Field(default=30, ge=1, le=365)
