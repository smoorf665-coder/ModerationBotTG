import os
from dataclasses import dataclass

@dataclass(frozen=True)
class Settings:
    bot_token: str
    database_url: str
    initial_owner_id: int | None

def load_settings() -> Settings:
    token = os.getenv("BOT_TOKEN", "").strip()
    database_url = os.getenv("DATABASE_URL", "").strip()
    if not token:
        raise RuntimeError("BOT_TOKEN environment variable is required")
    if not database_url:
        raise RuntimeError("DATABASE_URL environment variable is required")
    owner_raw = os.getenv("INITIAL_OWNER_ID", "").strip()
    owner_id = int(owner_raw) if owner_raw else None
    return Settings(token, database_url, owner_id)

settings = load_settings()
