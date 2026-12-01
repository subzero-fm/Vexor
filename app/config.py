from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Narrative summary via the local `claude` CLI (falls back to a stats sketch).
    claude_enabled: bool = True
    claude_bin: str = "claude"
    claude_model: str = "sonnet"
    claude_timeout: float = 30.0


settings = Settings()
