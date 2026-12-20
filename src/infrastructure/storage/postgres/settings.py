from pydantic_settings import BaseSettings, SettingsConfigDict


class PostgresSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+asyncpg://mirea_rag@localhost:5432/mirea_rag"
    # Заглушка до выбора модели эмбеддингов — см. .env.example.
    embedding_dim: int = 1024
