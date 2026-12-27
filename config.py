from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import List

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
MEDIA_DIR = DATA_DIR / "media"
OUTPUT_DIR = DATA_DIR / "outputs"
ASSETS_DIR = BASE_DIR / "assets"
DB_PATH = DATA_DIR / "emlak.db"

for _dir in (DATA_DIR, MEDIA_DIR, OUTPUT_DIR, ASSETS_DIR):
    _dir.mkdir(parents=True, exist_ok=True)

load_dotenv(BASE_DIR / ".env")


def _parse_int_list(raw: str) -> List[int]:
    result: List[int] = []
    for part in raw.split(","):
        part = part.strip()
        if part.isdigit():
            result.append(int(part))
    return result


def _parse_int(raw: str, default: int = 0) -> int:
    val = raw.strip()
    if not val:
        return default
    try:
        return int(val)
    except ValueError:
        return default


def update_env_var(key: str, value: str) -> None:
    env_path = BASE_DIR / ".env"
    lines = env_path.read_text(encoding="utf-8").splitlines() if env_path.exists() else []
    updated = False
    new_lines = []
    for line in lines:
        if line.strip().startswith(f"{key}="):
            new_lines.append(f"{key}={value}")
            updated = True
        else:
            new_lines.append(line)
    if not updated:
        new_lines.append(f"{key}={value}")
    env_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")


@dataclass
class Settings:
    office_bot_token: str = os.getenv("OFFICE_BOT_TOKEN", "").strip()
    customer_bot_token: str = os.getenv("CUSTOMER_BOT_TOKEN", "").strip()
    admin_ids: List[int] = field(
        default_factory=lambda: _parse_int_list(os.getenv("ADMIN_IDS", ""))
    )
    agent_ids: List[int] = field(
        default_factory=lambda: _parse_int_list(os.getenv("AGENT_IDS", ""))
    )
    raw_archive_channel_id: int = _parse_int(os.getenv("RAW_ARCHIVE_CHANNEL_ID", "0"))
    processed_archive_channel_id: int = _parse_int(os.getenv("PROCESSED_ARCHIVE_CHANNEL_ID", "0"))
    review_channel_id: int = _parse_int(os.getenv("REVIEW_CHANNEL_ID", "0"))
    music_channel_id: int = _parse_int(os.getenv("MUSIC_CHANNEL_ID", "0"))
    office_name: str = os.getenv("OFFICE_NAME", "Emlak Ofisi").strip()
    office_phone: str = os.getenv("OFFICE_PHONE", "").strip()
    office_instagram: str = os.getenv("OFFICE_INSTAGRAM", "").strip()
    office_website: str = os.getenv("OFFICE_WEBSITE", "").strip()
    office_city: str = os.getenv("OFFICE_CITY", "Kütahya").strip()
    office_auth_no: str = os.getenv("OFFICE_AUTH_NO", "").strip()
    office_logo_path: Path = BASE_DIR / os.getenv("OFFICE_LOGO_PATH", "assets/logo.png")
    reels_music_path: Path = BASE_DIR / os.getenv("REELS_MUSIC_PATH", "assets/music.mp3")
    default_lang: str = os.getenv("DEFAULT_LANG", "tr").strip().lower()
    ingest_api_key: str = os.getenv("INGEST_API_KEY", "").strip()
    ingest_port: int = _parse_int(os.getenv("INGEST_PORT", "8787"), 8787)
    media_public_base_url: str = os.getenv("MEDIA_PUBLIC_BASE_URL", "").strip()
    ig_user_id: str = os.getenv("IG_USER_ID", "").strip()
    ig_access_token: str = os.getenv("IG_ACCESS_TOKEN", "").strip()
    fb_page_id: str = os.getenv("FB_PAGE_ID", "").strip()
    fb_page_token: str = os.getenv("FB_PAGE_TOKEN", "").strip()
    tiktok_access_token: str = os.getenv("TIKTOK_ACCESS_TOKEN", "").strip()
    waha_url: str = os.getenv("WAHA_URL", "").strip()
    waha_api_key: str = os.getenv("WAHA_API_KEY", "").strip()
    whatsapp_channel_id: str = os.getenv("WHATSAPP_CHANNEL_ID", "").strip()


settings = Settings()
