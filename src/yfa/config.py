"""Central configuration loaded from environment / .env file."""

from __future__ import annotations

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings. Values come from environment variables or a .env file."""

    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    # --- Yahoo OAuth ---
    yahoo_consumer_key: str = Field("", alias="YAHOO_CONSUMER_KEY")
    yahoo_consumer_secret: str = Field("", alias="YAHOO_CONSUMER_SECRET")
    yahoo_token_file: str = Field("oauth2.json", alias="YAHOO_TOKEN_FILE")

    # --- LLM (OpenAI-compatible) ---
    openai_base_url: str = Field("https://api.openai.com/v1", alias="OPENAI_BASE_URL")
    openai_api_key: str = Field("not-needed", alias="OPENAI_API_KEY")
    llm_model: str = Field("gpt-4o-mini", alias="LLM_MODEL")
    llm_temperature: float = Field(0.2, alias="LLM_TEMPERATURE")

    # --- Agent behavior ---
    sports: str = Field("nfl,nba", alias="YFA_SPORTS")
    require_approval: bool = Field(True, alias="YFA_REQUIRE_APPROVAL")
    checkpoint_db: str = Field("checkpoints/agent.sqlite", alias="YFA_CHECKPOINT_DB")

    @property
    def sport_list(self) -> list[str]:
        return [s.strip().lower() for s in self.sports.split(",") if s.strip()]

    def require_yahoo_creds(self) -> None:
        if not self.yahoo_consumer_key or not self.yahoo_consumer_secret:
            raise RuntimeError(
                "Yahoo credentials missing. Set YAHOO_CONSUMER_KEY and "
                "YAHOO_CONSUMER_SECRET in your .env (see .env.example)."
            )


@lru_cache
def get_settings() -> Settings:
    return Settings()
