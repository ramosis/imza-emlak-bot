from __future__ import annotations

import logging
import tempfile
import uuid
from io import BytesIO
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image, ImageOps, UnidentifiedImageError
from telegram import Bot

from config import settings

logger = logging.getLogger(__name__)

_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".heic", ".heif"}
_VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".webm"}


def normalize_image_bytes(raw_bytes: bytes, max_dim: int = 2048, quality: int = 88) -> bytes:
    """Görseli doğrular, EXIF yönünü düzeltir ve standart JPEG baytlarına çevirir."""
    if not raw_bytes or len(raw_bytes) < 12:
        raise ValueError("Boş veya geçersiz görsel verisi.")
    try:
        with Image.open(BytesIO(raw_bytes)) as img:
            im = ImageOps.exif_transpose(img)
            if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
                rgba = im.convert("RGBA")
                bg = Image.new("RGB", rgba.size, (255, 255, 255))
                bg.paste(rgba, mask=rgba.split()[-1])
                im = bg
            elif im.mode != "RGB":
                im = im.convert("RGB")
            if max(im.size) > max_dim:
                im.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
            out = BytesIO()
            im.save(out, format="JPEG", quality=quality, optimize=True)
            return out.getvalue()
    except (UnidentifiedImageError, OSError) as exc:
        raise ValueError(f"Desteklenmeyen veya bozuk görsel: {exc}") from exc


def classify_message_media(message: Any) -> Tuple[Optional[str], str, bool, str]:
    """Telegram mesajındaki fotoğraf/video/dosya medyasını (type, file_id, is_document, ext) olarak çözer."""
    if getattr(message, "photo", None):
        return "photo", message.photo[-1].file_id, False, ".jpg"
    if getattr(message, "video", None):
        return "video", message.video.file_id, False, ".mp4"
    doc = getattr(message, "document", None)
    if doc:
        mime = (getattr(doc, "mime_type", None) or "").lower()
        fname = (getattr(doc, "file_name", None) or "").lower()
        ext = Path(fname).suffix.lower() if fname else ""
        if mime.startswith("image/") or ext in _IMAGE_EXTS:
            return "photo", doc.file_id, True, ext or ".jpg"
        if mime.startswith("video/") or ext in _VIDEO_EXTS:
            return "video", doc.file_id, True, ext or ".mp4"
        return None, "", True, ext
    return None, "", False, ""


async def extract_message_media_entry(
    bot: Bot, message: Any, staging_dir: Path
) -> Optional[Dict[str, str]]:
    """
    Mesajdaki medya fotoğraf/video ise Telegram file_id'yi döner;
    galeriden 'Dosya' (Document) olarak gönderildiyse JPEG/video olarak geçici dizine hazırlar.
    Desteklenmeyen dosya türünde ValueError fırlatır.
    """
    mtype, file_id, is_doc, ext = classify_message_media(message)
    if is_doc and mtype is None:
        raise ValueError("Desteklenmeyen dosya biçimi")
    if not mtype or not file_id:
        return None
    if not is_doc:
        return {"type": mtype, "file_id": file_id, "file_path": ""}

    staging_dir.mkdir(parents=True, exist_ok=True)
    tg_file = await bot.get_file(file_id)
    if mtype == "photo":
        raw = bytes(await tg_file.download_as_bytearray())
        jpg_bytes = normalize_image_bytes(raw)
        dest = staging_dir / f"doc_{uuid.uuid4().hex[:10]}.jpg"
        dest.write_bytes(jpg_bytes)
        return {"type": "photo", "file_id": "", "file_path": str(dest)}

    safe_ext = ext if ext in _VIDEO_EXTS else ".mp4"
    dest = staging_dir / f"doc_{uuid.uuid4().hex[:10]}{safe_ext}"
    await tg_file.download_to_drive(custom_path=str(dest))
    return {"type": "video", "file_id": "", "file_path": str(dest)}


async def archive_and_cleanup_staged_media(
    bot: Bot,
    db_obj: Any,
    prop: Dict[str, Any],
    media_id: int,
    media_type: str,
    file_path_str: str = "",
    telegram_file_id: str = "",
    room_label: str = "",
) -> bool:
    """Medyayı Ham Arşiv kanalına yedekler; yerel staging dosyasını Telegram file_id doğrulandıktan sonra siler."""
    from services.archive import archive_raw_media

    fpath_obj = Path(file_path_str) if file_path_str else None
    archived = await archive_raw_media(
        bot,
        prop,
        media_id,
        media_type,
        telegram_file_id=telegram_file_id,
        room_label=room_label,
        fallback_path=fpath_obj if (fpath_obj and fpath_obj.exists()) else None,
    )
    if archived and fpath_obj:
        row = db_obj.get_media_by_id(media_id)
        if row and (row.get("telegram_file_id") or "").strip():
            db_obj.clear_media_file_path(media_id)
            try:
                fpath_obj.unlink(missing_ok=True)
                if fpath_obj.parent.exists() and not any(fpath_obj.parent.iterdir()):
                    fpath_obj.parent.rmdir()
            except OSError:
                pass
    return archived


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


async def resolve_reels_music_to_temp(
    bot: Bot, track_choice: str, db_obj, target_dir: Path
) -> Tuple[Optional[Path], bool]:
    """Seçilen/varsayılan Telegram kanalı müziğini Zero-Disk olarak geçici klasöre indirir."""
    choice = (track_choice or "default").strip().lower()
    if choice == "mute":
        return None, True

    track: Optional[Dict[str, Any]] = None
    if choice.isdigit():
        track = db_obj.get_music_track(int(choice))
    if not track:
        track = db_obj.get_default_music_track()

    if track and (track.get("telegram_file_id") or "").strip():
        try:
            tg_file = await bot.get_file(track["telegram_file_id"])
            dest = target_dir / "bgm.mp3"
            await tg_file.download_to_drive(custom_path=str(dest))
            return dest, False
        except Exception as exc:
            logger.warning("Reels fon müziği indirilemedi (id=%s): %s", track.get("id"), exc)

    if settings.reels_music_path.exists():
        return settings.reels_music_path, False
    return None, False
