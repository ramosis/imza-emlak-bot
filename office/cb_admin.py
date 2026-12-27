from __future__ import annotations

import asyncio
import logging
import shutil
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Tuple

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, InputMediaPhoto, KeyboardButton, MenuButtonWebApp, ReplyKeyboardMarkup, Update, WebAppInfo
from telegram.constants import ParseMode
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    filters,
)

from config import DB_PATH, MEDIA_DIR, settings, update_env_var
from database import db
from services.archive import (
    archive_processed_media,
    archive_raw_media,
    send_processed_from_archive,
    send_raw_from_archive,
)
from services.content_generator import generate_social_pack
from services.formatting import format_price, format_property_card, listing_label, parse_price
from services.fsbo_scripts import FSBO_STATUS_LABELS, OBJECTION_CARDS, reminder_iso_from_days
from services.i18n import localize_kb, ui_t
from services.ingest_server import (
    _get_item_photo_urls,
    build_review_channel_caption,
    extract_portal_and_id,
    guess_title_from_url,
    normalize_listing_url,
    post_review_item_to_channel,
)
from services.locations import (
    CITIES,
    DEFAULT_CITY,
    DEFAULT_DISTRICT,
    DISTRICTS_BY_CITY,
    KUTAHYA_MERKEZ_NEIGHBORHOODS,
)
from services.media_generator import (
    DEFAULT_THEME,
    THEMES,
    generate_branded_image,
    generate_carousel,
    generate_reels_from_photos,
    generate_reels_from_video,
    generate_sold_card,
)
from services.notifier import notify_admins, notify_matching_customers, notify_price_drop_customers
from services.telegram_media import cleanup_paths, download_media_to_temp, has_media_source

logger = logging.getLogger(__name__)
from office.ui import (
    _bottom_reply_kb,
    _kb_for,
    _lang_for,
    _main_menu_keyboard,
    _property_actions_keyboard,
    _safe_edit_or_send,
    format_weekly_report_html,
)


def _render_agent_detail(target_id: int, admin_uid: int) -> tuple[str, InlineKeyboardMarkup] | None:
    ag = db.get_agent(target_id)
    if not ag and target_id in settings.admin_ids:
        ag = {"telegram_user_id": target_id, "full_name": f"Yönetici {target_id}", "phone": "", "role": "admin", "status": "approved", "lang": db.get_agent_lang(target_id)}
    if not ag:
        return None
    admin_lang = _lang_for(admin_uid)
    cur_lang = db.get_agent_lang(target_id)
    regs = db.get_agent_regions(target_id)
    reg_text = ", ".join(regs) if regs else ui_t(
        admin_lang,
        "<i>Atanmamış (Boştaki tüm bölgeleri görür)</i>",
        "<i>Nicht zugewiesen (sieht alle freien Gebiete)</i>",
    )
    lang_badge = "🇩🇪 Deutsch" if cur_lang == "de" else "🇹🇷 Türkçe"
    rows: List[List[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton(f"{'✅ ' if cur_lang == 'tr' else ''}🇹🇷 Türkçe", callback_data=f"adm:lang:{target_id}:tr"),
            InlineKeyboardButton(f"{'✅ ' if cur_lang == 'de' else ''}🇩🇪 Deutsch", callback_data=f"adm:lang:{target_id}:de"),
        ],
        [InlineKeyboardButton("📍 Bölge Ata / Düzenle (Liste)", callback_data=f"adm:regions:{target_id}:0")],
        [InlineKeyboardButton("✍️ Bölge Adını Elle Yaz", callback_data=f"adm:regions_txt:{target_id}")],
        [InlineKeyboardButton("🧹 Atanan Bölgeleri Temizle", callback_data=f"adm:regions_clear:{target_id}")],
    ]
    if ag.get("role") != "admin" and target_id != admin_uid:
        rows.append([InlineKeyboardButton("🚫 Danışman Yetkisini Kapat", callback_data=f"adm:revoke:{target_id}")])
    rows.append([InlineKeyboardButton("⬅️ Danışman Listesi", callback_data="menu:agents")])
    kb = _kb_for(admin_uid, InlineKeyboardMarkup(rows))
    text = ui_t(
        admin_lang,
        f"👤 <b>{ag['full_name']}</b>\n"
        f"📞 {ag.get('phone') or '-'} | ID: <code>{target_id}</code>\n"
        f"🌐 <b>Arayüz Dili:</b> {lang_badge}\n"
        f"📍 <b>Atanan Bölgeler:</b> {reg_text}\n\n"
        "<i>• Bölge atadığınızda o bölgedeki FSBO kayıtları diğer danışmanlara gizlenir.\n"
        "• Dil seçimi yalnızca uygulama buton ve açıklamalarını kapsar; portföy/ilan metinleri çevrilmez.</i>",
        f"👤 <b>{ag['full_name']}</b>\n"
        f"📞 {ag.get('phone') or '-'} | ID: <code>{target_id}</code>\n"
        f"🌐 <b>App-Sprache:</b> {lang_badge}\n"
        f"📍 <b>Zugewiesene Gebiete:</b> {reg_text}\n\n"
        "<i>• Bei Gebietszuweisung bleiben dortige FSBO-Einträge für andere verborgen.\n"
        "• Die Sprache betrifft nur UI-Buttons & Hinweise; Objekttexte bleiben unverändert.</i>",
    )
    return text, kb


async def handle_admin_callbacks(query, data: str, update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    admin_lang = _lang_for(query.from_user.id)
    if data == "menu:agents":
        if not db.is_admin(query.from_user.id):
            return True
        agents = db.list_agents()
        rows = []
        for a in agents:
            icon = "👑" if a["role"] == "admin" else ("🟢" if a["status"] == "approved" else ("🟡" if a["status"] == "pending" else "🔴"))
            regs = (a.get("assigned_regions") or "").strip()
            reg_tag = f" 📍{regs[:18]}" if regs else ""
            l_tag = " 🇩🇪" if (a.get("lang") or "tr") == "de" else ""
            label = f"{icon} {a['full_name']}{reg_tag}{l_tag}"
            if a["role"] == "admin":
                rows.append([InlineKeyboardButton(f"{label} (Yönetici)", callback_data=f"adm:agent:{a['telegram_user_id']}")])
            elif a["status"] == "approved":
                rows.append([InlineKeyboardButton(label, callback_data=f"adm:agent:{a['telegram_user_id']}")])
            else:
                rows.append([InlineKeyboardButton(f"{label} — ✅ Onayla", callback_data=f"adm:approve:{a['telegram_user_id']}")])
        rows.append([InlineKeyboardButton("⬅️ Ana Menü", callback_data="menu:home")])
        await query.edit_message_text(
            ui_t(
                admin_lang,
                "👥 <b>Danışman & Bölge Yönetimi</b>\nOnaylamak, bölge atamak veya dil seçmek için kişiye tıklayın:",
                "👥 <b>Berater- & Gebietsverwaltung</b>\nTippen Sie auf einen Berater für Freigabe, Gebiete oder Sprache:",
            ),
            reply_markup=_kb_for(query.from_user.id, InlineKeyboardMarkup(rows)),
            parse_mode=ParseMode.HTML,
        )
        return True

    if data.startswith("adm:agent:"):
        if not db.is_admin(query.from_user.id):
            return True
        target_id = int(data.split(":")[2])
        detail = _render_agent_detail(target_id, query.from_user.id)
        if not detail:
            return True
        text, kb = detail
        await query.edit_message_text(text, reply_markup=kb, parse_mode=ParseMode.HTML)
        return True

    if data.startswith("adm:lang:"):
        if not db.is_admin(query.from_user.id):
            return True
        _, _, target_s, new_lang = data.split(":")
        target_id = int(target_s)
        norm = db.set_agent_lang(target_id, new_lang)
        try:
            notify_txt = (
                "🌐 Ihre App-Sprache wurde auf <b>Deutsch</b> umgestellt (Buttons, Menüs & Hinweise).\n"
                "<i>Hinweis: Exposé-Titel, Beschreibungen und Kundennotizen bleiben unverändert.</i>"
                if norm == "de"
                else "🌐 Arayüz diliniz <b>Türkçe</b> olarak güncellendi."
            )
            await context.bot.send_message(
                chat_id=target_id,
                text=notify_txt,
                reply_markup=_bottom_reply_kb(target_id),
                parse_mode=ParseMode.HTML,
            )
        except Exception:
            pass
        detail = _render_agent_detail(target_id, query.from_user.id)
        if detail:
            text, kb = detail
            await query.edit_message_text(text, reply_markup=kb, parse_mode=ParseMode.HTML)
        return True

    if data.startswith("adm:regions:") or data.startswith("adm:reg_tog:"):
        if not db.is_admin(query.from_user.id):
            return True
        parts = data.split(":")
        target_id = int(parts[2])
        pool = KUTAHYA_MERKEZ_NEIGHBORHOODS + [d for d in DISTRICTS_BY_CITY.get(DEFAULT_CITY, []) if d != DEFAULT_DISTRICT]
        if data.startswith("adm:reg_tog:"):
            idx = int(parts[3])
            page = int(parts[4])
            reg_name = pool[idx]
            cur_regs = db.get_agent_regions(target_id)
            cur_norms = {db._tr_norm(r): r for r in cur_regs}
            key = db._tr_norm(reg_name)
            if key in cur_norms:
                cur_regs = [r for r in cur_regs if db._tr_norm(r) != key]
            else:
                cur_regs.append(reg_name)
            db.set_agent_regions(target_id, cur_regs)
        else:
            page = int(parts[3])

        cur_regs = db.get_agent_regions(target_id)
        cur_norms = {db._tr_norm(r) for r in cur_regs}
        other_norms = {db._tr_norm(r) for r in db.get_other_agents_regions(target_id)}
        per_page = 14
        start = page * per_page
        end = min(start + per_page, len(pool))
        rows: List[List[InlineKeyboardButton]] = []
        pair: List[InlineKeyboardButton] = []
        for idx in range(start, end):
            rname = pool[idx]
            rn = db._tr_norm(rname)
            if rn in cur_norms:
                lbl = f"✅ {rname}"
            elif rn in other_norms:
                lbl = f"🔒 {rname}"
            else:
                lbl = f"⬜ {rname}"
            pair.append(InlineKeyboardButton(lbl, callback_data=f"adm:reg_tog:{target_id}:{idx}:{page}"))
            if len(pair) == 2:
                rows.append(pair)
                pair = []
        if pair:
            rows.append(pair)
        nav = []
        if page > 0:
            nav.append(InlineKeyboardButton("⬅️ Önceki", callback_data=f"adm:regions:{target_id}:{page - 1}"))
        if end < len(pool):
            nav.append(InlineKeyboardButton("Sonraki ➡️", callback_data=f"adm:regions:{target_id}:{page + 1}"))
        if nav:
            rows.append(nav)
        rows.append([InlineKeyboardButton("✅ Kaydet / Danışmana Dön", callback_data=f"adm:agent:{target_id}")])
        ag = db.get_agent(target_id)
        await query.edit_message_text(
            ui_t(
                admin_lang,
                f"📍 <b>{ag['full_name'] if ag else target_id} — Bölge Seçimi</b>\n"
                "<i>✅ Seçili | 🔒 Başka danışmanda | ⬜ Boşta</i>",
                f"📍 <b>{ag['full_name'] if ag else target_id} — Gebietsauswahl</b>\n"
                "<i>✅ Gewählt | 🔒 Bei anderem Berater | ⬜ Frei</i>",
            ),
            reply_markup=_kb_for(query.from_user.id, InlineKeyboardMarkup(rows)),
            parse_mode=ParseMode.HTML,
        )
        return True

    if data.startswith("adm:regions_clear:"):
        if not db.is_admin(query.from_user.id):
            return True
        target_id = int(data.split(":")[2])
        db.set_agent_regions(target_id, [])
        await query.edit_message_text(
            ui_t(
                admin_lang,
                "🧹 Danışmanın atanmış bölgeleri temizlendi.",
                "🧹 Zugewiesene Gebiete des Beraters wurden entfernt.",
            ),
            reply_markup=_kb_for(
                query.from_user.id,
                InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Danışmana Dön", callback_data=f"adm:agent:{target_id}")]]),
            ),
        )
        return True

    if data.startswith("adm:approve:") or data.startswith("adm:revoke:"):
        if not db.is_admin(query.from_user.id):
            return True
        _, action, target_s = data.split(":")
        target_id = int(target_s)
        new_status = "approved" if action == "approve" else "revoked"
        db.set_agent_status(target_id, new_status)
        try:
            target_lang = _lang_for(target_id)
            if new_status == "approved":
                await context.bot.send_message(
                    chat_id=target_id,
                    text=ui_t(
                        target_lang,
                        f"✅ <b>{settings.office_name}</b> danışman kaydınız onaylandı! "
                        "/start yazarak panele erişebilirsiniz.",
                        f"✅ Ihre Berater-Registrierung bei <b>{settings.office_name}</b> wurde freigegeben! "
                        "Senden Sie /start, um das Panel zu öffnen.",
                    ),
                    parse_mode=ParseMode.HTML,
                )
            else:
                await context.bot.send_message(
                    chat_id=target_id,
                    text=ui_t(
                        target_lang,
                        "⛔ Ofis botu erişiminiz yönetici tarafından kapatılmıştır.",
                        "⛔ Ihr Zugriff auf den Büro-Bot wurde vom Administrator deaktiviert.",
                    ),
                )
        except Exception:
            pass
        await query.edit_message_text(
            ui_t(
                admin_lang,
                f"✅ Kullanıcı (<code>{target_id}</code>) durumu: <b>{'Onaylandı' if new_status == 'approved' else 'Yetki Kapatıldı'}</b>",
                f"✅ Benutzerstatus (<code>{target_id}</code>): <b>{'Freigegeben' if new_status == 'approved' else 'Gesperrt'}</b>",
            ),
            reply_markup=_kb_for(
                query.from_user.id,
                InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Danışman Yönetimi", callback_data="menu:agents")]]),
            ),
            parse_mode=ParseMode.HTML,
        )
        return True

    # -------------------- VERİTABANI YEDEĞİ --------------------
    if data == "menu:backup_db":
        if not DB_PATH.exists():
            return True
        caption = f"💾 <b>{settings.office_name} Veritabanı Yedeği (emlak.db)</b>"
        with open(DB_PATH, "rb") as f_db:
            await context.bot.send_document(
                chat_id=query.message.chat_id,
                document=f_db,
                filename="emlak.db",
                caption=caption,
                parse_mode=ParseMode.HTML,
            )
        if settings.raw_archive_channel_id:
            try:
                with open(DB_PATH, "rb") as f_db2:
                    await context.bot.send_document(
                        chat_id=settings.raw_archive_channel_id,
                        document=f_db2,
                        filename="emlak.db",
                        caption=f"{caption} (Otomatik Arşiv)",
                        parse_mode=ParseMode.HTML,
                    )
            except Exception as exc:
                logger.warning("DB arşive atılamadı: %s", exc)
        return True

    if data == "menu:stats":
        st = db.get_stats()
        raw_ch = (
            ui_t(admin_lang, f"✅ Bağlı (<code>{settings.raw_archive_channel_id}</code>)", f"✅ Verbunden (<code>{settings.raw_archive_channel_id}</code>)")
            if settings.raw_archive_channel_id
            else ui_t(admin_lang, "⚪ Bağlı değil (kanalda <code>/ham_arsiv</code> yazın)", "⚪ Nicht verbunden (<code>/ham_arsiv</code> im Kanal senden)")
        )
        proc_ch = (
            ui_t(admin_lang, f"✅ Bağlı (<code>{settings.processed_archive_channel_id}</code>)", f"✅ Verbunden (<code>{settings.processed_archive_channel_id}</code>)")
            if settings.processed_archive_channel_id
            else ui_t(admin_lang, "⚪ Bağlı değil (kanalda <code>/islenmis_arsiv</code> yazın)", "⚪ Nicht verbunden (<code>/islenmis_arsiv</code> im Kanal senden)")
        )
        pending_dels = db.list_pending_delete_requests() if db.is_admin(query.from_user.id) else []
        text = ui_t(
            admin_lang,
            f"📊 <b>{settings.office_name} — Özet</b>\n\n"
            f"🟢 Aktif Portföy: <b>{st['active_properties']}</b> (Toplam: {st['total_properties']})\n"
            f"🎯 Açık Müşteri Talebi: <b>{st['active_requests']}</b>\n"
            f"🤝 Açık Satıcı / Kiralayan Başvurusu: <b>{st['seller_leads']}</b>\n"
            f"📞 Açık FSBO / Takip Kaydı: <b>{st['fsbo_open']}</b>\n",
            f"📊 <b>{settings.office_name} — Übersicht</b>\n\n"
            f"🟢 Aktive Objekte: <b>{st['active_properties']}</b> (Gesamt: {st['total_properties']})\n"
            f"🎯 Offene Gesuche: <b>{st['active_requests']}</b>\n"
            f"🤝 Offene Eigentümer-Anfragen: <b>{st['seller_leads']}</b>\n"
            f"📞 Offene FSBO / Wiedervorlagen: <b>{st['fsbo_open']}</b>\n",
        )
        if db.is_admin(query.from_user.id):
            text += ui_t(
                admin_lang,
                f"🗑 Bekleyen Silme Talebi: <b>{len(pending_dels)}</b>\n",
                f"🗑 Offene Löschanträge: <b>{len(pending_dels)}</b>\n",
            )
        text += ui_t(
            admin_lang,
            f"\n📥 Ham Medya Arşivi: {raw_ch}\n✨ İşlenmiş İçerik Arşivi: {proc_ch}",
            f"\n📥 Roh-Medien-Archiv: {raw_ch}\n✨ Fertiges Content-Archiv: {proc_ch}",
        )
        kb_rows = [
            [InlineKeyboardButton("📈 Haftalık Rapor", callback_data="menu:weekly_report")],
            [InlineKeyboardButton("🤝 Satıcı Başvurularını Gör", callback_data="menu:seller_leads")],
        ]
        if db.is_admin(query.from_user.id):
            kb_rows.append(
                [
                    InlineKeyboardButton("🎵 Reels Müzik Kütüphanesi", callback_data="adm:music"),
                    InlineKeyboardButton("🪪 Yetki Belge No", callback_data="adm:auth_no"),
                ]
            )
            if pending_dels:
                kb_rows.append(
                    [InlineKeyboardButton(f"🗑 Silme Taleplerini Gör ({len(pending_dels)})", callback_data="menu:del_reqs")]
                )
        kb_rows.extend(
            [
                [InlineKeyboardButton("💾 Veritabanını Telegram'a Yedekle", callback_data="menu:backup_db")],
                [InlineKeyboardButton("⬅️ Ana Menü", callback_data="menu:home")],
            ]
        )
        await _safe_edit_or_send(query, text, context=context, reply_markup=InlineKeyboardMarkup(kb_rows), parse_mode=ParseMode.HTML)
        return True

    if data == "menu:del_reqs":
        if not db.is_admin(query.from_user.id):
            return True
        reqs = db.list_pending_delete_requests()
        if not reqs:
            await _safe_edit_or_send(
                query,
                "✅ Bekleyen portföy silme talebi yok.",
                context=context,
                reply_markup=_main_menu_keyboard(query.from_user.id),
            )
            return True
        rows = [
            [
                InlineKeyboardButton(
                    f"🗑 {r['property_code']} — {r['reason'] or 'Sebep yok'}",
                    callback_data=f"delreq:view:{r['id']}",
                )
            ]
            for r in reqs
        ]
        rows.append([InlineKeyboardButton("⬅️ Ofis Özeti", callback_data="menu:stats")])
        await _safe_edit_or_send(
            query,
            f"🗑 <b>Bekleyen Silme Talepleri ({len(reqs)})</b>\nİncelemek için seçin:",
            context=context,
            reply_markup=InlineKeyboardMarkup(rows),
            parse_mode=ParseMode.HTML,
        )
        return True

    if data.startswith("delreq:view:"):
        if not db.is_admin(query.from_user.id):
            return True
        req_id = int(data.split(":")[2])
        req = db.get_delete_request(req_id)
        if not req or req["status"] != "pending":
            await _safe_edit_or_send(
                query,
                "Bu silme talebi zaten sonuçlandırılmış.",
                context=context,
                reply_markup=_main_menu_keyboard(query.from_user.id),
            )
            return True
        ag = db.get_agent(int(req["requested_by"]))
        requester = ag["full_name"] if ag else str(req["requested_by"])
        kb = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("✅ Onayla ve Kalıcı Sil", callback_data=f"delreq:approve:{req_id}")],
                [
                    InlineKeyboardButton("⚪ Silme, Pasife Al", callback_data=f"delreq:passive:{req_id}"),
                    InlineKeyboardButton("❌ Talebi Reddet", callback_data=f"delreq:reject:{req_id}"),
                ],
                [InlineKeyboardButton("⬅️ Silme Talepleri", callback_data="menu:del_reqs")],
            ]
        )
        await _safe_edit_or_send(
            query,
            f"🗑 <b>PORTFÖY SİLME TALEBİ #{req_id}</b>\n\n"
            f"🏠 <b>{req['property_code']}</b> — {req['property_title']}\n"
            f"👤 Talep Eden: {requester}\n"
            f"📝 Sebep: <b>{req['reason'] or '-'}</b>",
            context=context,
            reply_markup=kb,
            parse_mode=ParseMode.HTML,
        )
        return True


    if data.startswith("delreq:send:"):
        _, _, prop_id_s, reason = data.split(":", 3)
        prop_id = int(prop_id_s)
        prop = db.get_property(prop_id)
        if not prop:
            await _safe_edit_or_send(query, "Portföy bulunamadı.", context=context, reply_markup=_main_menu_keyboard(query.from_user.id))
            return True
        req = db.add_delete_request(
            property_id=prop_id,
            property_code=prop["code"],
            property_title=prop["title"],
            requested_by=query.from_user.id,
            reason=reason,
        )
        ag = db.get_agent(query.from_user.id)
        requester = ag["full_name"] if ag else query.from_user.full_name
        kb = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("✅ Onayla ve Kalıcı Sil", callback_data=f"delreq:approve:{req['id']}")],
                [
                    InlineKeyboardButton("⚪ Silme, Pasife Al", callback_data=f"delreq:passive:{req['id']}"),
                    InlineKeyboardButton("❌ Talebi Reddet", callback_data=f"delreq:reject:{req['id']}"),
                ],
            ]
        )
        await notify_admins(
            context.bot,
            f"🗑 <b>PORTFÖY SİLME TALEBİ #{req['id']}</b>\n\n"
            f"🏠 <b>{prop['code']}</b> — {prop['title']}\n"
            f"👤 Talep Eden: {requester}\n"
            f"📝 Sebep: <b>{reason}</b>",
            reply_markup=kb,
        )
        await _safe_edit_or_send(
            query,
            f"✅ <b>{prop['code']}</b> için silme talebiniz (<i>{reason}</i>) yönetici onayına gönderildi.",
            context=context,
            reply_markup=_property_actions_keyboard(prop_id, query.from_user.id),
            parse_mode=ParseMode.HTML,
        )
        return True

    if data.startswith("delreq:approve:") or data.startswith("delreq:passive:") or data.startswith("delreq:reject:"):
        if not db.is_admin(query.from_user.id):
            return True
        _, action, req_id_s = data.split(":")
        req_id = int(req_id_s)
        req = db.get_delete_request(req_id)
        if not req or req["status"] != "pending":
            await _safe_edit_or_send(query, "ℹ️ Bu silme talebi daha önce sonuçlandırılmış.", context=context)
            return True

        if action == "approve":
            deleted = db.delete_property(req["property_id"])
            db.resolve_delete_request(req_id, "approved")
            if deleted:
                prop_dir = MEDIA_DIR / deleted["code"]
                if prop_dir.exists():
                    shutil.rmtree(prop_dir, ignore_errors=True)
            admin_msg = f"✅ <b>{req['property_code']}</b> silme talebi onaylandı ve portföy kalıcı olarak silindi."
            user_msg = f"✅ <b>{req['property_code']}</b> için gönderdiğiniz silme talebi yönetici tarafından onaylandı ve portföy silindi."
        elif action == "passive":
            db.update_property_status(req["property_id"], "pasif")
            db.resolve_delete_request(req_id, "passived")
            admin_msg = f"⚪ <b>{req['property_code']}</b> silinmedi, <b>pasife alındı</b>."
            user_msg = f"⚪ <b>{req['property_code']}</b> silinmek yerine yönetici tarafından <b>pasife alındı</b>."
        else:
            db.resolve_delete_request(req_id, "rejected")
            admin_msg = f"❌ <b>{req['property_code']}</b> silme talebi reddedildi."
            user_msg = f"❌ <b>{req['property_code']}</b> için gönderdiğiniz silme talebi yönetici tarafından reddedildi."

        try:
            await context.bot.send_message(
                chat_id=int(req["requested_by"]),
                text=user_msg,
                parse_mode=ParseMode.HTML,
            )
        except Exception:
            pass

        await _safe_edit_or_send(
            query,
            admin_msg,
            context=context,
            reply_markup=_main_menu_keyboard(query.from_user.id),
            parse_mode=ParseMode.HTML,
        )
        return True

    if data == "menu:weekly_report":
        uid = query.from_user.id
        lang = _lang_for(uid)
        rep = db.get_weekly_performance(days=7)
        kb = _kb_for(
            uid,
            InlineKeyboardMarkup(
                [
                    [InlineKeyboardButton("🔄 Yenile", callback_data="menu:weekly_report")],
                    [InlineKeyboardButton("⬅️ Ofis Özeti", callback_data="menu:stats")],
                    [InlineKeyboardButton("🏠 Ana Menü", callback_data="menu:home")],
                ]
            ),
        )
        await _safe_edit_or_send(
            query,
            format_weekly_report_html(rep, lang=lang),
            context=context,
            reply_markup=kb,
            parse_mode=ParseMode.HTML,
        )
        return True

    if data == "adm:music" or data.startswith("adm:music_def:") or data.startswith("adm:music_del:"):
        uid = query.from_user.id
        if not db.is_admin(uid):
            return True
        lang = _lang_for(uid)
        if data.startswith("adm:music_def:"):
            tid = int(data.split(":")[2])
            db.set_default_music_track(tid)
        elif data.startswith("adm:music_del:"):
            tid = int(data.split(":")[2])
            db.delete_music_track(tid)

        tracks = db.list_music_tracks(limit=25)
        ch_txt = (
            f"<code>{settings.music_channel_id}</code>"
            if settings.music_channel_id
            else ui_t(lang, "<i>Bağlı değil (Kanalda /muzik_kanali yazın)</i>", "<i>Nicht verknüpft (/muzik_kanali im Kanal schreiben)</i>")
        )
        lines = [
            ui_t(lang, "🎵 <b>Reels Telifsiz Müzik Kütüphanesi (Zero-Disk)</b>", "🎵 <b>Reels Musikbibliothek (Zero-Disk)</b>"),
            ui_t(lang, f"Müzik Kanalı: {ch_txt}", f"Musikkanal: {ch_txt}"),
            ui_t(
                lang,
                "<i>Kanalınıza attığınız tüm MP3/sesler otomatik olarak Reels stüdyosuna eklenir.</i>",
                "<i>Alle MP3s im Musikkanal werden automatisch für das Reels-Studio erfasst.</i>",
            ),
            "",
        ]
        rows: List[List[InlineKeyboardButton]] = [
            [InlineKeyboardButton("➕ MP3 / Ses Yükle", callback_data="adm:music_up")]
        ]
        if not tracks:
            lines.append(ui_t(lang, "<i>Henüz müzik parçası yok.</i>", "<i>Noch keine Musikstücke vorhanden.</i>"))
        for tr in tracks[:12]:
            star = "⭐ " if tr.get("is_default") else "🎵 "
            dur = f" ({tr['duration']}sn)" if tr.get("duration") else ""
            lines.append(f"{star}<b>{tr['title']}</b>{dur}")
            row_btns = []
            if not tr.get("is_default"):
                row_btns.append(
                    InlineKeyboardButton(f"⭐ Varsayılan: {tr['title'][:14]}", callback_data=f"adm:music_def:{tr['id']}")
                )
            else:
                row_btns.append(InlineKeyboardButton(f"✅ Varsayılan ({tr['title'][:12]})", callback_data="adm:music"))
            row_btns.append(InlineKeyboardButton("🗑 Sil", callback_data=f"adm:music_del:{tr['id']}"))
            rows.append(row_btns)
        rows.append([InlineKeyboardButton("⬅️ İstatistikler & Ayarlar", callback_data="menu:stats")])
        await _safe_edit_or_send(
            query,
            "\n".join(lines),
            context=context,
            reply_markup=_kb_for(uid, InlineKeyboardMarkup(rows)),
            parse_mode=ParseMode.HTML,
        )
        return True

    return False
