"""Application configuration."""

import os
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    HOSPITAL_API_BASE_URL: str = os.getenv(
        "HOSPITAL_API_BASE_URL", "https://hospital-directory.onrender.com"
    )
    MAX_CSV_ROWS: int = 20
    MAX_CONCURRENCY: int = 5          # parallel requests to upstream API
    SYNC_WAIT_SECONDS: float = 90.0   # how long POST /bulk waits before returning async
    HTTP_TIMEOUT: float = 30.0        # per-request timeout to upstream

    class Config:
        env_file = ".env"
        extra = "ignore"


settings = Settings()
