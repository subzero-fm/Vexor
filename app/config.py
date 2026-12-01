from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Narrative summary via the local `claude` CLI (falls back to a stats sketch).
    claude_enabled: bool = True
    claude_bin: str = "claude"
    claude_model: str = "sonnet"
    claude_timeout: float = 90.0  # rich 6-section synthesis measured ~35s on Sonnet

    # Two-pass digest for large accounts: Haiku condenses chronological chunks
    # of the whole public archive (concurrently), then Sonnet writes the report.
    claude_map_model: str = "haiku"
    claude_map_timeout: float = 20.0
    claude_map_concurrency: int = 3
    digest_threshold: int = 120     # public items; at or below this, single pass
    digest_chunk_size: int = 150
    digest_max_chunks: int = 6


settings = Settings()
