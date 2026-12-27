from __future__ import annotations

import shutil
import subprocess
import tempfile
import textwrap
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import imageio_ffmpeg
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

from config import OUTPUT_DIR, settings
from services.formatting import format_price, listing_label

# ---------------------------------------------------------------------------
# ULUSLARARASI LÜKS EDİTORYAL TEMA PALETLERİ
# ---------------------------------------------------------------------------

THEMES: Dict[str, Dict[str, Any]] = {
    "editorial_dark": {
        "name": "Editoryal Lüks",
        "is_light": False,
        "bg": (14, 17, 22, 255),
        "accent": (229, 198, 126, 255),         # Şampanya altın (#E5C67E)
        "accent_soft": (229, 198, 126, 150),
        "text_primary": (250, 248, 244, 255),
        "text_secondary": (214, 210, 202, 255),
        "text_muted": (175, 170, 160, 235),
        "glass_tint": (14, 18, 26, 175),
        "glass_border": (229, 198, 126, 145),
        "pill_tint": (14, 18, 26, 158),
        "frame_color": (229, 198, 126, 130),
        "divider": (229, 198, 126, 120),
        "outro_bg": (14, 17, 22, 255),
    },
    "minimal_cream": {
        "name": "Minimalist Mimari",
        "is_light": True,
        "bg": (245, 241, 234, 255),             # Sıcak alabaster / krem (#F5F1EA)
        "accent": (154, 123, 79, 255),          # Mat bronz (#9A7B4F)
        "accent_soft": (154, 123, 79, 145),
        "text_primary": (28, 28, 30, 255),      # Derin antrasit (#1C1C1E)
        "text_secondary": (78, 74, 68, 255),
        "text_muted": (118, 112, 102, 255),
        "glass_tint": (245, 241, 234, 205),
        "glass_border": (154, 123, 79, 150),
        "pill_tint": (245, 241, 234, 212),
        "frame_color": (196, 186, 170, 220),
        "divider": (154, 123, 79, 130),
        "outro_bg": (245, 241, 234, 255),
    },
    "investment_navy": {
        "name": "Kurumsal Yatırım",
        "is_light": False,
        "bg": (13, 21, 38, 255),                # Derin lacivert (#0D1526)
        "accent": (224, 164, 88, 255),          # Sıcak bakır-altın (#E0A458)
        "accent_soft": (224, 164, 88, 155),
        "text_primary": (248, 250, 252, 255),
        "text_secondary": (203, 213, 225, 255),
        "text_muted": (158, 174, 196, 235),
        "glass_tint": (13, 21, 38, 188),
        "glass_border": (224, 164, 88, 155),
        "pill_tint": (13, 21, 38, 172),
        "frame_color": (224, 164, 88, 125),
        "divider": (224, 164, 88, 125),
        "outro_bg": (13, 21, 38, 255),
    },
}

DEFAULT_THEME = "editorial_dark"


def _get_theme(theme: Optional[str]) -> Dict[str, Any]:
    return THEMES.get(theme or DEFAULT_THEME, THEMES[DEFAULT_THEME])


# ---------------------------------------------------------------------------
# TİPOGRAFİ YARDIMCILARI (TÜRKÇE KARAKTER DESTEKLİ)
# ---------------------------------------------------------------------------

def _load_serif_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    candidates = (
        [
            "C:/Windows/Fonts/georgiab.ttf",
            "C:/Windows/Fonts/cambriab.ttf",
            "C:/Windows/Fonts/timesbd.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
        ]
        if bold
        else [
            "C:/Windows/Fonts/georgia.ttf",
            "C:/Windows/Fonts/cambria.ttc",
            "C:/Windows/Fonts/times.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
        ]
    )
    for path in candidates:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _load_sans_font(
    size: int, bold: bool = False, light: bool = False
) -> ImageFont.FreeTypeFont:
    if bold:
        candidates = [
            "C:/Windows/Fonts/segoeuib.ttf",
            "C:/Windows/Fonts/bahnschrift.ttf",
            "C:/Windows/Fonts/calibrib.ttf",
            "C:/Windows/Fonts/arialbd.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        ]
    elif light:
        candidates = [
            "C:/Windows/Fonts/segoeuil.ttf",
            "C:/Windows/Fonts/calibril.ttf",
            "C:/Windows/Fonts/segoeui.ttf",
            "C:/Windows/Fonts/arial.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        ]
    else:
        candidates = [
            "C:/Windows/Fonts/segoeui.ttf",
            "C:/Windows/Fonts/bahnschrift.ttf",
            "C:/Windows/Fonts/calibri.ttf",
            "C:/Windows/Fonts/arial.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        ]
    for path in candidates:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _measure_tracked_text(
    draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, tracking: float = 4.0
) -> Tuple[float, float]:
    if not text:
        return 0.0, 0.0
    total_w = 0.0
    max_h = 0.0
    for idx, ch in enumerate(text):
        bb = draw.textbbox((0, 0), ch, font=font)
        cw = bb[2] - bb[0]
        ch_h = bb[3] - bb[1]
        total_w += cw
        if idx < len(text) - 1:
            total_w += tracking
        if ch_h > max_h:
            max_h = ch_h
    return total_w, max_h


def _draw_tracked_text(
    draw: ImageDraw.ImageDraw,
    xy: Tuple[float, float],
    text: str,
    font: ImageFont.FreeTypeFont,
    fill: Tuple[int, int, int, int],
    tracking: float = 4.0,
    anchor: str = "la",
) -> None:
    if not text:
        return
    tw, th = _measure_tracked_text(draw, text, font, tracking=tracking)
    x, y = xy
    if "m" in anchor or anchor.startswith("m"):
        x -= tw / 2.0
    elif anchor.startswith("r"):
        x -= tw
    if anchor.endswith("m"):
        y -= th / 2.0

    cursor_x = x
    for ch in text:
        draw.text((cursor_x, y), ch, font=font, fill=fill)
        bb = draw.textbbox((0, 0), ch, font=font)
        cursor_x += (bb[2] - bb[0]) + tracking


def _tr_upper(text: str) -> str:
    return (text or "").replace("i", "İ").replace("ı", "I").upper()


# ---------------------------------------------------------------------------
# GÖRSEL & BUZLU CAM (GLASSMORPHISM) YARDIMCILARI
# ---------------------------------------------------------------------------

def _fit_cover(img: Image.Image, target_size: Tuple[int, int]) -> Image.Image:
    img = ImageOps.exif_transpose(img).convert("RGBA")
    return ImageOps.fit(img, target_size, method=Image.Resampling.LANCZOS)


def _add_vignette(base: Image.Image, top_alpha: int = 115, bottom_alpha: int = 140) -> Image.Image:
    w, h = base.size
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    top_h = int(h * 0.18)
    for y in range(top_h):
        alpha = int(top_alpha * ((1 - y / max(top_h, 1)) ** 1.3))
        draw.line([(0, y), (w, y)], fill=(10, 12, 16, alpha))

    bot_start = int(h * 0.62)
    bot_h = h - bot_start
    for y in range(bot_start, h):
        ratio = (y - bot_start) / max(bot_h, 1)
        alpha = int(bottom_alpha * (ratio ** 1.4))
        draw.line([(0, y), (w, y)], fill=(10, 12, 16, alpha))

    return Image.alpha_composite(base, overlay)


def _draw_glass_card(
    canvas: Image.Image,
    box: Tuple[int, int, int, int],
    radius: int = 20,
    blur_radius: int = 22,
    tint: Tuple[int, int, int, int] = (14, 18, 26, 175),
    border_color: Tuple[int, int, int, int] = (229, 198, 126, 145),
    border_width: int = 1,
) -> None:
    x1, y1, x2, y2 = [int(v) for v in box]
    cw, ch = max(x2 - x1, 1), max(y2 - y1, 1)

    cropped = canvas.crop((x1, y1, x2, y2)).filter(ImageFilter.GaussianBlur(radius=blur_radius))
    tint_layer = Image.new("RGBA", (cw, ch), tint)
    frosted = Image.alpha_composite(cropped, tint_layer)

    mask = Image.new("L", (cw, ch), 0)
    ImageDraw.Draw(mask).rounded_rectangle([(0, 0), (cw - 1, ch - 1)], radius=radius, fill=255)

    canvas.paste(frosted, (x1, y1), mask)

    border_layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    ImageDraw.Draw(border_layer).rounded_rectangle(
        [(x1, y1), (x2, y2)],
        radius=radius,
        outline=border_color,
        width=border_width,
    )
    canvas.alpha_composite(border_layer)


def _draw_inset_frame(
    canvas: Image.Image,
    margin: int = 34,
    color: Tuple[int, int, int, int] = (229, 198, 126, 130),
    width: int = 1,
) -> None:
    w, h = canvas.size
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(layer).rectangle(
        [(margin, margin), (w - margin, h - margin)],
        outline=color,
        width=width,
    )
    canvas.alpha_composite(layer)


def _paste_logo(
    canvas: Image.Image,
    xy: Tuple[int, int],
    max_size: Tuple[int, int] = (190, 90),
    anchor: str = "ra",
    for_light_bg: bool = False,
) -> bool:
    logo_path = settings.office_logo_path
    if for_light_bg:
        dark_variant = logo_path.with_name(f"{logo_path.stem}_dark{logo_path.suffix}")
        if dark_variant.exists():
            logo_path = dark_variant
    if not logo_path.exists():
        return False
    try:
        logo = Image.open(logo_path).convert("RGBA")
        logo.thumbnail(max_size, Image.Resampling.LANCZOS)
        x, y = xy
        if anchor == "ra":
            x -= logo.width
        elif anchor == "ma":
            x -= logo.width // 2
        elif anchor == "mm":
            x -= logo.width // 2
            y -= logo.height // 2
        canvas.alpha_composite(logo, (int(x), int(y)))
        return True
    except OSError:
        return False


def _location_line(prop: Dict[str, Any]) -> str:
    parts = [p.strip() for p in [prop.get("city", ""), prop.get("district", ""), prop.get("neighborhood", "")] if p and p.strip()]
    return "  •  ".join(_tr_upper(p) for p in parts[:3])


def _specs_list(prop: Dict[str, Any]) -> List[str]:
    specs: List[str] = []
    if prop.get("rooms"):
        specs.append(str(prop["rooms"]).strip())
    if prop.get("area_sqm"):
        specs.append(f"{prop['area_sqm']} m²")
    if prop.get("floor"):
        specs.append(str(prop["floor"]).strip())
    if prop.get("property_type") and len(specs) < 3:
        specs.append(str(prop["property_type"]).strip())
    return specs[:4]


def _compliance_line(prop: Dict[str, Any]) -> str:
    parts: List[str] = []
    if settings.office_auth_no:
        parts.append(f"Yetki Belgesi: {settings.office_auth_no}")
    if prop.get("eids_code"):
        parts.append(f"EİDS: {prop['eids_code']}")
    elif prop.get("code"):
        parts.append(f"Ref: {prop['code']}")
    return "   |   ".join(parts)


def _contact_line() -> str:
    parts = [p for p in [settings.office_phone, settings.office_instagram, settings.office_website] if p]
    return "   •   ".join(parts) if parts else settings.office_name


def _draw_top_header(
    canvas: Image.Image,
    prop: Dict[str, Any],
    th: Dict[str, Any],
    frame_margin: int = 34,
) -> None:
    w = canvas.width
    pad = frame_margin + 28
    draw = ImageDraw.Draw(canvas)

    # Sol üst: zarif ince pill (SATILIK / KİRALIK)
    badge_text = _tr_upper(listing_label(prop["listing_type"]))
    font_badge = _load_sans_font(20, bold=True)
    tw, th_txt = _measure_tracked_text(draw, badge_text, font_badge, tracking=3.5)
    bw, bh = int(tw + 44), int(th_txt + 26)
    _draw_glass_card(
        canvas,
        (pad, pad, pad + bw, pad + bh),
        radius=bh // 2,
        blur_radius=14,
        tint=th["pill_tint"],
        border_color=th["glass_border"],
        border_width=1,
    )
    draw = ImageDraw.Draw(canvas)
    _draw_tracked_text(
        draw,
        (pad + bw / 2, pad + bh / 2 - 2),
        badge_text,
        font_badge,
        fill=th["accent"] if not th["is_light"] else th["text_primary"],
        tracking=3.5,
        anchor="mm",
    )

    # Sağ üst: logo veya zarif serif marka imzası
    if not _paste_logo(canvas, (w - pad, pad - 10), max_size=(165, 115), anchor="ra", for_light_bg=False):
        font_brand = _load_serif_font(26, bold=True)
        _draw_tracked_text(
            draw,
            (w - pad, pad + bh / 2 - 2),
            _tr_upper(settings.office_name),
            font_brand,
            fill=(250, 248, 244, 255),
            tracking=4.0,
            anchor="rm",
        )


def _draw_specs_row(
    draw: ImageDraw.ImageDraw,
    x_start: int,
    y_center: int,
    specs: List[str],
    font: ImageFont.FreeTypeFont,
    text_color: Tuple[int, int, int, int],
    divider_color: Tuple[int, int, int, int],
) -> None:
    if not specs:
        return
    cx = x_start
    for i, sp in enumerate(specs):
        bb = draw.textbbox((0, 0), sp, font=font)
        tw = bb[2] - bb[0]
        th_h = bb[3] - bb[1]
        draw.text((cx, y_center - th_h / 2 - 2), sp, font=font, fill=text_color)
        cx += tw + 24
        if i < len(specs) - 1:
            draw.line([(cx, y_center - 13), (cx, y_center + 13)], fill=divider_color, width=2)
            cx += 24


# ---------------------------------------------------------------------------
# KAPAK TASARIMI: KOYU EDİTORYAL CAM / LACİVERT YATIRIM / MİNİMALİST KREM
# ---------------------------------------------------------------------------

def _render_editorial_dark_cover(
    prop: Dict[str, Any],
    photo_path: Path,
    size: Tuple[int, int],
    th: Dict[str, Any],
) -> Image.Image:
    w, h = size
    is_story = h > 1600
    canvas = _fit_cover(Image.open(photo_path), size)
    canvas = _add_vignette(canvas, top_alpha=125, bottom_alpha=155)

    frame_margin = 34
    _draw_inset_frame(canvas, margin=frame_margin, color=th["frame_color"], width=1)
    _draw_top_header(canvas, prop, th, frame_margin=frame_margin)

    # Alt buzlu cam (glassmorphism) kart
    card_margin = frame_margin + 24
    card_bottom = h - (132 if is_story else frame_margin + 28)
    card_h = 445 if is_story else 390
    card_top = card_bottom - card_h
    _draw_glass_card(
        canvas,
        (card_margin, card_top, w - card_margin, card_bottom),
        radius=22,
        blur_radius=24,
        tint=th["glass_tint"],
        border_color=th["glass_border"],
        border_width=1,
    )

    draw = ImageDraw.Draw(canvas)
    pad_x = card_margin + 44
    inner_w = w - 2 * pad_x
    cy = card_top + (38 if is_story else 32)

    # Konum (tracked uppercase)
    loc = _location_line(prop)
    if loc:
        font_loc = _load_sans_font(20, bold=True)
        _draw_tracked_text(draw, (pad_x, cy), loc, font_loc, fill=th["accent"], tracking=4.0)
        cy += 42

    # Başlık (Editoryal Serif)
    font_title = _load_serif_font(46 if is_story else 42, bold=True)
    max_chars = 28 if is_story else 30
    wrapped = textwrap.wrap(prop["title"], width=max_chars)[:2]
    for line in wrapped:
        draw.text((pad_x, cy), line, font=font_title, fill=th["text_primary"])
        cy += 58 if is_story else 52
    cy += 14

    # İnce yatay çizgi
    draw.line([(pad_x, cy), (pad_x + inner_w, cy)], fill=th["divider"], width=1)
    cy += 24

    # Fiyat (büyük zarif vurgu) + Sağda opsiyonel özellik özeti
    font_price = _load_serif_font(52 if is_story else 46, bold=True)
    price_text = format_price(prop["price"], prop.get("currency", "TL"))
    draw.text((pad_x, cy), price_text, font=font_price, fill=th["accent"])
    cy += 72 if is_story else 64

    # Mimari özellik şeridi (3+1 | 145 m² | 4. Kat)
    specs = _specs_list(prop)
    if specs:
        font_spec = _load_sans_font(25, bold=False)
        _draw_specs_row(draw, pad_x, cy + 16, specs, font_spec, th["text_secondary"], th["divider"])
        cy += 54

    # İletişim + EİDS / Yetki Belgesi ince satır
    footer_y = card_bottom - 68
    draw.line([(pad_x, footer_y), (pad_x + inner_w, footer_y)], fill=(255, 255, 255, 40), width=1)
    font_contact = _load_sans_font(20, light=True)
    draw.text((pad_x, footer_y + 12), _contact_line(), font=font_contact, fill=th["text_secondary"])

    comp = _compliance_line(prop)
    if comp:
        font_comp = _load_sans_font(16, light=True)
        bb = draw.textbbox((0, 0), comp, font=font_comp)
        draw.text((w - pad_x - (bb[2] - bb[0]), footer_y + 16), comp, font=font_comp, fill=th["text_muted"])

    return canvas


def _render_minimal_cream_cover(
    prop: Dict[str, Any],
    photo_path: Path,
    size: Tuple[int, int],
    th: Dict[str, Any],
) -> Image.Image:
    """Architectural Digest / Sotheby's sıcak krem dergi kapağı düzeni."""
    w, h = size
    is_story = h > 1600
    canvas = Image.new("RGBA", size, th["bg"])

    outer_pad = 44
    photo_h = int(h * (0.61 if is_story else 0.62))
    photo_box = (outer_pad, outer_pad, w - outer_pad, outer_pad + photo_h)
    pw, ph = photo_box[2] - photo_box[0], photo_box[3] - photo_box[1]

    hero = _fit_cover(Image.open(photo_path), (pw, ph))
    canvas.paste(hero, (photo_box[0], photo_box[1]))

    draw = ImageDraw.Draw(canvas)
    draw.rectangle(photo_box, outline=th["frame_color"], width=2)

    # Fotoğrafın sol üstünde zarif sade etiket
    badge_text = _tr_upper(listing_label(prop["listing_type"]))
    font_badge = _load_sans_font(19, bold=True)
    tw, th_txt = _measure_tracked_text(draw, badge_text, font_badge, tracking=3.5)
    bw, bh = int(tw + 38), int(th_txt + 22)
    draw.rectangle([(outer_pad + 24, outer_pad + 24), (outer_pad + 24 + bw, outer_pad + 24 + bh)], fill=th["bg"])
    _draw_tracked_text(
        draw,
        (outer_pad + 24 + bw / 2, outer_pad + 24 + bh / 2 - 2),
        badge_text,
        font_badge,
        fill=th["text_primary"],
        tracking=3.5,
        anchor="mm",
    )

    # Alt dergi tipografi alanı
    pad_x = outer_pad + 8
    inner_w = w - 2 * pad_x
    cy = outer_pad + photo_h + (54 if is_story else 42)

    # Üst satır: Konum (sol) + Marka (sağ)
    loc = _location_line(prop)
    font_loc = _load_sans_font(21, bold=True)
    if loc:
        _draw_tracked_text(draw, (pad_x, cy), loc, font_loc, fill=th["accent"], tracking=4.0)

    has_logo = _paste_logo(canvas, (w - pad_x, cy - 28), max_size=(145, 92), anchor="ra", for_light_bg=True)
    if not has_logo:
        font_brand = _load_serif_font(22, bold=True)
        _draw_tracked_text(
            draw,
            (w - pad_x, cy - 2),
            _tr_upper(settings.office_name),
            font_brand,
            fill=th["text_primary"],
            tracking=3.5,
            anchor="ra",
        )
    cy += (64 if is_story else 54) if has_logo else (48 if is_story else 40)

    # Başlık (büyük zarif serif)
    font_title = _load_serif_font(50 if is_story else 44, bold=False)
    wrapped = textwrap.wrap(prop["title"], width=28)[:2]
    for line in wrapped:
        draw.text((pad_x, cy), line, font=font_title, fill=th["text_primary"])
        cy += 62 if is_story else 54
    cy += 18

    draw.line([(pad_x, cy), (pad_x + inner_w, cy)], fill=th["divider"], width=1)
    cy += 26

    # Fiyat (sol) + özellik şeridi
    font_price = _load_serif_font(50 if is_story else 44, bold=True)
    draw.text((pad_x, cy), format_price(prop["price"], prop.get("currency", "TL")), font=font_price, fill=th["accent"])
    cy += 72 if is_story else 64

    specs = _specs_list(prop)
    if specs:
        font_spec = _load_sans_font(25, bold=False)
        _draw_specs_row(draw, pad_x, cy + 16, specs, font_spec, th["text_secondary"], th["divider"])

    # Alt footer + EİDS / Yetki Belgesi
    footer_y = h - (124 if is_story else 64)
    draw.line([(pad_x, footer_y - 16), (pad_x + inner_w, footer_y - 16)], fill=th["frame_color"], width=1)
    font_contact = _load_sans_font(20, light=False)
    draw.text((pad_x, footer_y), _contact_line(), font=font_contact, fill=th["text_secondary"])

    comp = _compliance_line(prop)
    if comp:
        font_comp = _load_sans_font(16, light=False)
        bb = draw.textbbox((0, 0), comp, font=font_comp)
        draw.text((w - pad_x - (bb[2] - bb[0]), footer_y + 4), comp, font=font_comp, fill=th["text_muted"])

    return canvas


def _render_cover_canvas(
    prop: Dict[str, Any],
    photo_path: Path,
    size: Tuple[int, int],
    theme: str = DEFAULT_THEME,
) -> Image.Image:
    th = _get_theme(theme)
    if th["is_light"]:
        return _render_minimal_cream_cover(prop, photo_path, size, th)
    return _render_editorial_dark_cover(prop, photo_path, size, th)


# ---------------------------------------------------------------------------
# TEMİZ ODA KARESİ (REELS ARA KARELERİ & KARUSEL SLAYTLARI)
# ---------------------------------------------------------------------------

def _render_clean_room_canvas(
    photo_path: Path,
    size: Tuple[int, int],
    room_label: str = "",
    theme: str = DEFAULT_THEME,
    counter_text: str = "",
) -> Image.Image:
    w, h = size
    is_story = h > 1600
    th = _get_theme(theme)

    canvas = _fit_cover(Image.open(photo_path), size)
    canvas = _add_vignette(canvas, top_alpha=85, bottom_alpha=95)
    frame_margin = 34
    _draw_inset_frame(canvas, margin=frame_margin, color=th["frame_color"], width=1)

    draw = ImageDraw.Draw(canvas)
    pad = frame_margin + 28

    # Üst sağ zarif marka adı / logo
    if not _paste_logo(canvas, (w - pad, pad - 8), max_size=(135, 92), anchor="ra", for_light_bg=False):
        font_brand = _load_serif_font(22, bold=True)
        _draw_tracked_text(
            draw,
            (w - pad, pad + 6),
            _tr_upper(settings.office_name),
            font_brand,
            fill=(250, 248, 244, 235),
            tracking=4.0,
            anchor="ra",
        )

    # Sol alt zarif oda etiketi pill (fotoğrafı hiç boğmaz)
    bottom_y = h - (170 if is_story else 96)
    label_text = _tr_upper(room_label.strip()) if room_label and room_label.strip().lower() != "genel" else ""
    if label_text:
        font_lbl = _load_sans_font(22, bold=True)
        tw, th_txt = _measure_tracked_text(draw, label_text, font_lbl, tracking=4.0)
        bw, bh = int(tw + 52), int(th_txt + 30)
        _draw_glass_card(
            canvas,
            (pad, bottom_y - bh, pad + bw, bottom_y),
            radius=bh // 2,
            blur_radius=16,
            tint=th["pill_tint"],
            border_color=th["glass_border"],
            border_width=1,
        )
        draw = ImageDraw.Draw(canvas)
        _draw_tracked_text(
            draw,
            (pad + bw / 2, bottom_y - bh / 2 - 2),
            label_text,
            font_lbl,
            fill=th["accent"] if not th["is_light"] else th["text_primary"],
            tracking=4.0,
            anchor="mm",
        )

    # Sağ alt sayfa sayacı (Karusel için: 02 / 06)
    if counter_text:
        font_cnt = _load_sans_font(20, bold=True)
        cw, ch = 104, 46
        _draw_glass_card(
            canvas,
            (w - pad - cw, bottom_y - ch, w - pad, bottom_y),
            radius=ch // 2,
            blur_radius=14,
            tint=th["pill_tint"],
            border_color=th["glass_border"],
            border_width=1,
        )
        draw = ImageDraw.Draw(canvas)
        _draw_tracked_text(
            draw,
            (w - pad - cw / 2, bottom_y - ch / 2 - 2),
            counter_text,
            font_cnt,
            fill=th["text_primary"],
            tracking=2.0,
            anchor="mm",
        )

    return canvas


# ---------------------------------------------------------------------------
# MARKA KAPANIŞ KARTI (OUTRO / KARUSEL SON SLAYT)
# ---------------------------------------------------------------------------

def _render_outro_canvas(
    prop: Dict[str, Any],
    size: Tuple[int, int],
    theme: str = DEFAULT_THEME,
) -> Image.Image:
    w, h = size
    th = _get_theme(theme)
    canvas = Image.new("RGBA", size, th["outro_bg"])
    _draw_inset_frame(canvas, margin=46, color=th["frame_color"], width=1)
    _draw_inset_frame(canvas, margin=58, color=(th["frame_color"][0], th["frame_color"][1], th["frame_color"][2], 55), width=1)

    draw = ImageDraw.Draw(canvas)
    center_x = w // 2
    cy = int(h * 0.24)

    # Üst logo veya büyük marka adı
    if _paste_logo(canvas, (center_x, cy), max_size=(300, 230), anchor="mm", for_light_bg=th["is_light"]):
        cy += 155
    else:
        font_brand = _load_serif_font(62, bold=True)
        _draw_tracked_text(
            draw,
            (center_x, cy),
            _tr_upper(settings.office_name),
            font_brand,
            fill=th["accent"],
            tracking=10.0,
            anchor="mm",
        )
        cy += 64

        font_sub = _load_sans_font(18, light=True)
        _draw_tracked_text(
            draw,
            (center_x, cy),
            "GAYRİMENKUL & YATIRIM DANIŞMANLIĞI",
            font_sub,
            fill=th["text_muted"],
            tracking=4.5,
            anchor="mm",
        )
        cy += 58

    draw.line([(center_x - 110, cy), (center_x + 110, cy)], fill=th["accent"], width=2)
    cy += 64

    # Portföy özeti
    font_loc = _load_sans_font(22, bold=True)
    loc = _location_line(prop)
    if loc:
        _draw_tracked_text(draw, (center_x, cy), loc, font_loc, fill=th["text_secondary"], tracking=4.0, anchor="mm")
        cy += 50

    font_price = _load_serif_font(56, bold=True)
    price_txt = format_price(prop["price"], prop.get("currency", "TL"))
    bb = draw.textbbox((0, 0), price_txt, font=font_price)
    draw.text((center_x - (bb[2] - bb[0]) / 2, cy - 28), price_txt, font=font_price, fill=th["accent"])
    cy += 68

    specs = _specs_list(prop)
    if specs:
        spec_line = "   |   ".join(specs)
        font_sp = _load_sans_font(26, light=False)
        bb = draw.textbbox((0, 0), spec_line, font=font_sp)
        draw.text((center_x - (bb[2] - bb[0]) / 2, cy - 12), spec_line, font=font_sp, fill=th["text_secondary"])
        cy += 78

    # CTA
    cta = "Yerinde özel sunum için iletişime geçin"
    font_cta = _load_serif_font(30, bold=False)
    bb = draw.textbbox((0, 0), cta, font=font_cta)
    draw.text((center_x - (bb[2] - bb[0]) / 2, cy), cta, font=font_cta, fill=th["text_primary"])
    cy += 72

    # İletişim bilgileri
    contact = _contact_line()
    font_c = _load_sans_font(26, bold=True)
    bb = draw.textbbox((0, 0), contact, font=font_c)
    draw.text((center_x - (bb[2] - bb[0]) / 2, cy), contact, font=font_c, fill=th["accent"])

    # Alt uyumluluk satırı (Yetki Belgesi & EİDS)
    comp = _compliance_line(prop)
    if comp:
        font_comp = _load_sans_font(18, light=True)
        bb = draw.textbbox((0, 0), comp, font=font_comp)
        draw.text((center_x - (bb[2] - bb[0]) / 2, h - 130), comp, font=font_comp, fill=th["text_muted"])

    return canvas


# ---------------------------------------------------------------------------
# DIŞA AÇIK ÜRETİM FONKSİYONLARI
# ---------------------------------------------------------------------------

def generate_branded_image(
    prop: Dict[str, Any],
    photo_path: Path,
    format_type: str = "story",
    theme: str = DEFAULT_THEME,
) -> Path:
    """
    format_type: 'story' (1080x1920) veya 'post' (1080x1350)
    theme: 'editorial_dark' | 'minimal_cream' | 'investment_navy'
    """
    is_story = format_type == "story"
    size = (1080, 1920) if is_story else (1080, 1350)
    canvas = _render_cover_canvas(prop, Path(photo_path), size, theme=theme)
    out_path = OUTPUT_DIR / f"{prop['code']}_{format_type}_{theme}.jpg"
    canvas.convert("RGB").save(out_path, "JPEG", quality=94)
    return out_path


def generate_carousel(
    prop: Dict[str, Any],
    photo_items: List[Any],
    theme: str = DEFAULT_THEME,
) -> List[Path]:
    """
    4:5 (1080x1350) kaydırmalı Instagram Karusel seti üretir:
      1. Slayt: Dergi kapağı
      2..N. Slaytlar: Temiz oda fotoğrafları + minimal oda etiketi + sayfa sayacı
      Son Slayt: Marka kapanış / iletişim kartı
    """
    if not photo_items:
        raise ValueError("Karusel üretmek için en az 1 fotoğraf gerekli.")

    normalized: List[Tuple[Path, str]] = []
    for item in photo_items[:7]:
        if isinstance(item, tuple):
            normalized.append((Path(item[0]), (item[1] or "").strip()))
        else:
            normalized.append((Path(item), ""))

    total_slides = len(normalized) + 1  # +1 kapanış kartı
    out_paths: List[Path] = []
    size = (1080, 1350)

    # Slayt 1: Editoryal kapak
    cover_canvas = _render_cover_canvas(prop, normalized[0][0], size, theme=theme)
    cover_out = OUTPUT_DIR / f"{prop['code']}_car_01_{theme}.jpg"
    cover_canvas.convert("RGB").save(cover_out, "JPEG", quality=94)
    out_paths.append(cover_out)

    # Slayt 2..N: Temiz oda fotoğrafları
    for idx, (p_path, room_label) in enumerate(normalized[1:], start=2):
        counter = f"{idx:02d} / {total_slides:02d}"
        slide_canvas = _render_clean_room_canvas(
            p_path, size, room_label=room_label, theme=theme, counter_text=counter
        )
        slide_out = OUTPUT_DIR / f"{prop['code']}_car_{idx:02d}_{theme}.jpg"
        slide_canvas.convert("RGB").save(slide_out, "JPEG", quality=94)
        out_paths.append(slide_out)

    # Son slayt: Marka kapanış kartı
    outro_canvas = _render_outro_canvas(prop, size, theme=theme)
    outro_out = OUTPUT_DIR / f"{prop['code']}_car_{total_slides:02d}_{theme}.jpg"
    outro_canvas.convert("RGB").save(outro_out, "JPEG", quality=94)
    out_paths.append(outro_out)

    return out_paths


def generate_sold_card(
    prop: Dict[str, Any],
    photo_path: Path,
    format_type: str = "post",
    theme: str = DEFAULT_THEME,
) -> Path:
    """Sosyal kanıt için zarif 'SATILDI' / 'KİRALANDI' kartı üretir."""
    is_story = format_type == "story"
    size = (1080, 1920) if is_story else (1080, 1350)
    w, h = size
    th = _get_theme(theme)

    raw = _fit_cover(Image.open(photo_path), size)
    # Hafif karartılmış & desature edilmiş editoryal arka plan
    rgb_desat = ImageEnhance.Color(raw.convert("RGB")).enhance(0.45)
    rgb_dark = ImageEnhance.Brightness(rgb_desat).enhance(0.62)
    canvas = rgb_dark.convert("RGBA")

    _draw_inset_frame(canvas, margin=40, color=th["frame_color"], width=1)

    band_h = 400
    band_top = (h - band_h) // 2
    _paste_logo(canvas, (w // 2, band_top - 110), max_size=(210, 145), anchor="mm", for_light_bg=False)
    _draw_glass_card(
        canvas,
        (68, band_top, w - 68, band_top + band_h),
        radius=20,
        blur_radius=20,
        tint=(14, 17, 22, 190),
        border_color=th["accent"],
        border_width=2,
    )

    draw = ImageDraw.Draw(canvas)
    center_x = w // 2
    status_word = "S A T I L D I" if prop.get("listing_type") == "satilik" else "K İ R A L A N D I"

    font_brand = _load_serif_font(26, bold=True)
    _draw_tracked_text(
        draw,
        (center_x, band_top + 66),
        _tr_upper(settings.office_name),
        font_brand,
        fill=th["accent"],
        tracking=6.0,
        anchor="mm",
    )

    draw.line([(center_x - 80, band_top + 104), (center_x + 80, band_top + 104)], fill=th["accent_soft"], width=1)

    font_main = _load_serif_font(76 if is_story else 68, bold=True)
    bb = draw.textbbox((0, 0), status_word, font=font_main)
    draw.text((center_x - (bb[2] - bb[0]) / 2, band_top + 132), status_word, font=font_main, fill=(250, 248, 244, 255))

    loc = _location_line(prop)
    if loc:
        font_loc = _load_sans_font(21, bold=True)
        _draw_tracked_text(
            draw,
            (center_x, band_top + 260),
            loc,
            font_loc,
            fill=th["accent"],
            tracking=3.5,
            anchor="mm",
        )

    specs = _specs_list(prop)
    if specs:
        font_sp = _load_sans_font(24, light=False)
        sp_txt = "   |   ".join(specs)
        bb = draw.textbbox((0, 0), sp_txt, font=font_sp)
        draw.text((center_x - (bb[2] - bb[0]) / 2, band_top + 298), sp_txt, font=font_sp, fill=(226, 222, 214, 255))

    note = "Yeni sahipleri için hayırlı olsun."
    font_note = _load_serif_font(22, bold=False)
    bb = draw.textbbox((0, 0), note, font=font_note)
    draw.text((center_x - (bb[2] - bb[0]) / 2, band_top + 344), note, font=font_note, fill=(200, 195, 185, 255))

    out_path = OUTPUT_DIR / f"{prop['code']}_sold_{format_type}.jpg"
    canvas.convert("RGB").save(out_path, "JPEG", quality=94)
    return out_path


def _create_transparent_video_overlay(
    prop: Dict[str, Any], out_path: Path, theme: str = DEFAULT_THEME
) -> Path:
    """Ham videonun üstüne bindirilecek minimal editoryal şeffaf 1080x1920 PNG katmanı."""
    w, h = 1080, 1920
    th = _get_theme(theme)
    base = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    base = _add_vignette(base, top_alpha=95, bottom_alpha=125)
    _draw_inset_frame(base, margin=34, color=th["frame_color"], width=1)
    _draw_top_header(base, prop, th, frame_margin=34)

    # Alt minimal şerit (ham videoyu kapatmadan)
    bar_bottom = h - 140
    bar_top = bar_bottom - 148
    _draw_glass_card(
        base,
        (58, bar_top, w - 58, bar_bottom),
        radius=18,
        blur_radius=12,
        tint=(14, 18, 26, 165),
        border_color=th["glass_border"],
        border_width=1,
    )
    draw = ImageDraw.Draw(base)
    px = 92
    font_price = _load_serif_font(44, bold=True)
    draw.text((px, bar_top + 20), format_price(prop["price"], prop.get("currency", "TL")), font=font_price, fill=th["accent"])

    loc = _location_line(prop)
    font_loc = _load_sans_font(19, bold=True)
    if loc:
        _draw_tracked_text(draw, (px, bar_top + 80), loc, font_loc, fill=th["text_primary"], tracking=3.0)

    comp = _compliance_line(prop)
    if comp:
        font_comp = _load_sans_font(15, light=True)
        draw.text((px, bar_top + 112), comp, font=font_comp, fill=th["text_muted"])

    base.save(out_path, "PNG")
    return out_path


def generate_reels_from_photos(
    prop: Dict[str, Any],
    photo_items: List[Any],
    seconds_per_photo: float = 2.6,
    theme: str = DEFAULT_THEME,
    music_path: Optional[Path] = None,
    mute: bool = False,
) -> Path:
    """
    Sinematik Intro -> Temiz Oda Kareleri -> Marka Kapanış (Outro) kurgulu,
    yumuşak geçişli (xfade) 1080x1920 dikey Instagram Reels MP4 üretir.
    """
    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    out_path = OUTPUT_DIR / f"{prop['code']}_reels_{theme}.mp4"

    normalized: List[Tuple[Path, str]] = []
    for item in photo_items[:9]:
        if isinstance(item, tuple):
            normalized.append((Path(item[0]), (item[1] or "").strip()))
        else:
            normalized.append((Path(item), ""))

    if not normalized:
        raise ValueError("Video üretmek için en az 1 fotoğraf gerekli.")

    size = (1080, 1920)
    fps = 25
    fade_dur = 0.45
    tmp_dir = Path(tempfile.mkdtemp(prefix="emlak_reels_"))

    try:
        slides: List[Tuple[Path, float, str]] = []

        # 1. Intro (kapak karesi, 3.0 sn)
        intro_canvas = _render_cover_canvas(prop, normalized[0][0], size, theme=theme)
        intro_path = tmp_dir / "slide_00_intro.jpg"
        intro_canvas.convert("RGB").save(intro_path, "JPEG", quality=94)
        slides.append((intro_path, 3.0, "in"))

        # 2. Temiz oda kareleri (2.6 sn)
        room_source = normalized[1:] if len(normalized) > 1 else normalized
        for idx, (p_path, room_label) in enumerate(room_source, start=1):
            room_canvas = _render_clean_room_canvas(p_path, size, room_label=room_label, theme=theme)
            r_path = tmp_dir / f"slide_{idx:02d}_room.jpg"
            room_canvas.convert("RGB").save(r_path, "JPEG", quality=94)
            motion = "out" if idx % 2 == 1 else "in"
            slides.append((r_path, seconds_per_photo, motion))

        # 3. Outro (marka kapanış kartı, 2.6 sn)
        outro_canvas = _render_outro_canvas(prop, size, theme=theme)
        outro_path = tmp_dir / "slide_99_outro.jpg"
        outro_canvas.convert("RGB").save(outro_path, "JPEG", quality=94)
        slides.append((outro_path, 2.6, "static"))

        clip_paths: List[Path] = []
        durations: List[float] = []

        for idx, (slide_img, dur, motion) in enumerate(slides):
            frames = int(round(dur * fps))
            clip_file = tmp_dir / f"clip_{idx:02d}.mp4"

            if motion == "in":
                vf = (
                    f"scale=1200:2134,"
                    f"zoompan=z='min(zoom+0.0009,1.08)':d={frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s=1080x1920:fps={fps},"
                    f"format=yuv420p,settb=AVTB"
                )
            elif motion == "out":
                vf = (
                    f"scale=1200:2134,"
                    f"zoompan=z='if(eq(on,1),1.08,max(zoom-0.0009,1.0))':d={frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s=1080x1920:fps={fps},"
                    f"format=yuv420p,settb=AVTB"
                )
            else:
                vf = f"scale=1080:1920,fps={fps},format=yuv420p,settb=AVTB"

            cmd = [
                ffmpeg_exe,
                "-y",
                "-loop", "1",
                "-i", str(slide_img),
                "-vf", vf,
                "-t", f"{dur:.2f}",
                "-c:v", "libx264",
                "-preset", "veryfast",
                "-crf", "22",
                "-pix_fmt", "yuv420p",
                "-an",
                str(clip_file),
            ]
            subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            clip_paths.append(clip_file)
            durations.append(dur)

        # Klipleri yumuşak xfade geçişleriyle birleştir
        chosen_music = None if mute else (music_path if music_path is not None else settings.reels_music_path)
        has_music = bool(chosen_music and Path(chosen_music).exists())

        if len(clip_paths) == 1:
            shutil.copyfile(clip_paths[0], out_path)
            return out_path

        cmd_merge: List[str] = [ffmpeg_exe, "-y"]
        for cp in clip_paths:
            cmd_merge.extend(["-i", str(cp)])
        if has_music:
            cmd_merge.extend(["-stream_loop", "-1", "-i", str(chosen_music)])

        filter_parts: List[str] = []
        for i in range(len(clip_paths)):
            filter_parts.append(f"[{i}:v]fps={fps},format=yuv420p,settb=AVTB[v{i}]")

        prev_label = "[v0]"
        running_dur = durations[0]
        for i in range(1, len(clip_paths)):
            offset = max(running_dur - fade_dur, 0.2)
            out_label = "[outv]" if i == len(clip_paths) - 1 else f"[xf{i}]"
            filter_parts.append(
                f"{prev_label}[v{i}]xfade=transition=fade:duration={fade_dur:.2f}:offset={offset:.2f}{out_label}"
            )
            prev_label = out_label
            running_dur = running_dur + durations[i] - fade_dur

        cmd_merge.extend(["-filter_complex", ";".join(filter_parts), "-map", "[outv]"])
        if has_music:
            music_idx = len(clip_paths)
            cmd_merge.extend(
                ["-map", f"{music_idx}:a:0", "-c:a", "aac", "-b:a", "128k", "-shortest"]
            )

        cmd_merge.extend(
            [
                "-c:v", "libx264",
                "-preset", "veryfast",
                "-crf", "22",
                "-pix_fmt", "yuv420p",
                "-movflags", "+faststart",
                str(out_path),
            ]
        )
        subprocess.run(cmd_merge, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return out_path
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def generate_reels_from_video(
    prop: Dict[str, Any],
    video_path: Path,
    theme: str = DEFAULT_THEME,
    music_path: Optional[Path] = None,
    mute: bool = False,
) -> Path:
    """
    Danışmanın çektiği ham videoyu 1080x1920 dikey Reels formatına uyarlayıp
    üzerine minimal editoryal marka katmanı ekler.
    """
    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    out_path = OUTPUT_DIR / f"{prop['code']}_reels_video_{theme}.mp4"
    chosen_music = None if mute else (music_path if music_path is not None else settings.reels_music_path)
    has_music = bool(chosen_music and Path(chosen_music).exists())

    tmp_dir = Path(tempfile.mkdtemp(prefix="emlak_vid_"))
    try:
        overlay_png = _create_transparent_video_overlay(prop, tmp_dir / "overlay.png", theme=theme)
        filter_complex = (
            "[0:v]scale=1080:1920:force_original_aspect_ratio=increase,"
            "crop=1080:1920,setsar=1[bg];"
            "[bg][1:v]overlay=0:0:format=auto,format=yuv420p[outv]"
        )
        cmd = [
            ffmpeg_exe,
            "-y",
            "-i", str(video_path),
            "-i", str(overlay_png),
        ]
        if has_music:
            cmd.extend(["-stream_loop", "-1", "-i", str(chosen_music)])
        cmd.extend(["-filter_complex", filter_complex, "-map", "[outv]"])
        if mute:
            cmd.append("-an")
        elif has_music:
            cmd.extend(["-map", "2:a:0", "-c:a", "aac", "-b:a", "128k", "-shortest"])
        else:
            cmd.extend(["-map", "0:a?", "-c:a", "aac", "-b:a", "128k"])
        cmd.extend(
            [
                "-c:v", "libx264",
                "-preset", "veryfast",
                "-crf", "22",
                "-movflags", "+faststart",
                str(out_path),
            ]
        )
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return out_path
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
