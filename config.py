"""Application configuration loaded from environment variables."""

from __future__ import annotations

import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


def _resolve_database_url() -> str:
    url = (
        os.getenv("DATABASE_URL")
        or os.getenv("POSTGRES_URL")
        or os.getenv("POSTGRES_URL_NON_POOLING")
        or ""
    ).strip()
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://") :]
    return url


class Config:
    HOST: str = os.getenv("HOST", "127.0.0.1")
    PORT: int = int(os.getenv("PORT", "5050"))
    DEBUG: bool = os.getenv("DEBUG", "false").lower() in ("1", "true", "yes")
    IS_VERCEL: bool = os.getenv("VERCEL", "").lower() in ("1", "true", "yes")

    DATABASE_URL: str = _resolve_database_url()

    _default_db = "/tmp/life.db" if IS_VERCEL else str(BASE_DIR / "data" / "life.db")
    DB_PATH: Path = Path(os.getenv("LIFE_DB_PATH", _default_db))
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
    APP_VERSION: str = "1.1.0"
