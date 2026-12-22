"""Application configuration loaded from environment variables."""

from __future__ import annotations

import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


class Config:
    HOST: str = os.getenv("HOST", "127.0.0.1")
    PORT: int = int(os.getenv("PORT", "5050"))
    DEBUG: bool = os.getenv("DEBUG", "false").lower() in ("1", "true", "yes")

    DB_PATH: Path = Path(os.getenv("LIFE_DB_PATH", str(BASE_DIR / "data" / "life.db")))
    if not DB_PATH.is_absolute():
        DB_PATH = BASE_DIR / DB_PATH

    GITHUB_USERNAME: str = os.getenv("GITHUB_USERNAME", "").strip()
    GITHUB_TOKEN: str = os.getenv("GITHUB_TOKEN", "").strip()

    API_KEY: str = os.getenv("LIFE_API_KEY", "").strip()
    REQUIRE_KEY_FOR_READ: bool = os.getenv("REQUIRE_KEY_FOR_READ", "false").lower() in (
        "1",
        "true",
        "yes",
    )
    APP_VERSION: str = "1.0.0"
