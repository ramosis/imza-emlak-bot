from __future__ import annotations

import logging
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Tuple

from telegram import Bot

from config import settings

logger = logging.getLogger(__name__)


def has_media_source(m: Dict[str, Any]) -> bool:
    """Medyanın Telegram bulutunda veya (eski kayıtlar için) yerel diskte erişilebilir olup olmadığını döner."""
    if (m.get("telegram_file_id") or "").strip():
        return True
    if (m.get("customer_file_id") or "").strip():
        return True
    fp = (m.get("file_path") or "").strip()
    if fp and Path(fp).exists():
        return True
    return False


async def download_media_to_temp(
    bot: Bot, media_rows: List[Dict[str, Any]]
) -> Tuple[Path, List[Tuple[Dict[str, Any], Path]]]:
    """
    Sadece render işlemi süresince gereken medyaları geçici bir klasöre (tmp) indirir.
    İşlem bitince çağıran taraf tmp_dir klasörünü silmelidir (sıfır kalıcı disk).
    """
    tmp_dir = Path(tempfile.mkdtemp(prefix="imza_tgmedia_"))
    result: List[Tuple[Dict[str, Any], Path]] = []

    for idx, m in enumerate(media_rows):
        fp = (m.get("file_path") or "").strip()
        if fp and Path(fp).exists():
            result.append((m, Path(fp)))
            continue

        fid = (m.get("telegram_file_id") or "").strip()
        if not fid:
            continue

        try:
            tg_file = await bot.get_file(fid)
            ext = ".mp4" if m.get("media_type") == "video" else ".jpg"
            dest = tmp_dir / f"{idx:02d}{ext}"
            await tg_file.download_to_drive(custom_path=str(dest))
            result.append((m, dest))
        except Exception as exc:
            logger.warning("Telegram medyası geçici klasöre indirilemedi (id=%s): %s", m.get("id"), exc)

    return tmp_dir, result


async def fetch_photo_bytes_from_office_bot(telegram_file_id: str) -> bytes:
    """
    Müşteri botu ilk gösterimde Ofis botunun file_id'sinden görseli diske hiç yazmadan
    doğrudan bellek (RAM) üzerinden çeker.
    """
    async with Bot(token=settings.office_bot_token) as obot:
        tg_file = await obot.get_file(telegram_file_id)
        data = await tg_file.download_as_bytearray()
        return bytes(data)


def cleanup_paths(*paths: Path) -> None:
    """Üretilen geçici çıktı dosyalarını diskten güvenle temizler."""
    for p in paths:
        try:
            if p and Path(p).exists():
                Path(p).unlink()
        except OSError:
            pass
