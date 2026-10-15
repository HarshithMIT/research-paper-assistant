from pathlib import Path

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="RPA_", env_file=".env", extra="ignore")

    environment: str = "local"
    database_url: str = "sqlite+aiosqlite:///.data/research.db"
    data_dir: Path = Path(".data")
    auth_secret: SecretStr = SecretStr("")
    openai_api_key: SecretStr = SecretStr("")
    allowed_origins: list[str] = ["http://127.0.0.1:8000", "http://localhost:8000",
                                  "http://127.0.0.1:5173", "http://localhost:5173"]
    session_seconds: int = Field(default=28800, gt=0)
    max_libraries: int = 5
    max_papers: int = 100
    max_file_bytes: int = 25 * 1024 * 1024
    max_storage_bytes: int = 2 * 1024 * 1024 * 1024
    max_pages: int = 100
    parser_timeout: int = 60
    auth_requests_per_minute: int = 20
    web_dist: Path = Path("web/dist")

    @model_validator(mode="after")
    def local_release_only(self):
        if self.environment != "local":
            raise ValueError("This foundation release is local-only; public deployment is not enabled.")
        if len(self.auth_secret.get_secret_value()) < 32:
            raise ValueError("RPA_AUTH_SECRET must contain at least 32 characters. Run scripts/setup.py.")
        return self
