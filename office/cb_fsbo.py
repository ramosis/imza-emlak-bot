from __future__ import annotations

import logging
from typing import Any, Dict, List

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, InputMediaPhoto, Update, WebAppInfo
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from database import db
from office.ui import (
    _extract_nb_label,
    _get_mini_app_url,
    _kb_for,
    _lang_for,
    _safe_edit_or_send,
    _send_card_with_optional_photo,
)
from services.formatting import format_price
from services.fsbo_scripts import FSBO_STATUS_LABELS, OBJECTION_CARDS, fsbo_status_label, reminder_iso_from_days
from services.i18n import ui_t
from services.ingest_server import _get_item_photo_urls, build_fsbo_channel_caption

logger = logging.getLogger(__name__)


def _format_fsbo_sqm(l: Dict[str, Any], lang: str = "tr") -> str:
    bits = []
    if l.get("gross_sqm"):
        bits.append(f"{ui_t(lang, 'Brüt', 'Brutto')}: {l['gross_sqm']} m²")
    if l.get("net_sqm"):
        bits.append(f"{ui_t(lang, 'Net', 'Netto')}: {l['net_sqm']} m²")
    return " / ".join(bits)


async def handle_fsbo_callbacks(query, data: str, update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    uid_cur = query.from_user.id
    lang = _lang_for(uid_cur)
    if data.startswith("chfsbo:"):
        _, action, fid_s = data.split(":")
        fid = int(fid_s)
        it = db.get_fsbo_lead(fid)
        if not it:
            return True
        uid = query.from_user.id
        ag = db.get_agent(uid)
        agent_name = ag["full_name"] if ag else (query.from_user.full_name or str(uid))

        async def _edit_channel_post(badge: str, reply_kb: InlineKeyboardMarkup | None = None) -> None:
            new_cap = build_fsbo_channel_caption(db.get_fsbo_lead(fid) or it, badge_line=badge)
            try:
                if query.message and query.message.photo:
                    await query.edit_message_caption(caption=new_cap[:1020], reply_markup=reply_kb, parse_mode=ParseMode.HTML)
                else:
                    await query.edit_message_text(text=new_cap, reply_markup=reply_kb, parse_mode=ParseMode.HTML)
            except Exception as exc:
                logger.debug("FSBO kanal mesajı güncellenemedi: %s", exc)

        if action == "drop":
            db.update_fsbo_lead_action(fid, "olumsuz", "", assigned_to=uid)
            await _edit_channel_post(f"🚫 <b>Olumsuz / Kapatıldı</b> ({agent_name})")
            return True
        if action == "agency":
            db.upsert_fsbo_ingest({**it, "url": it.get("listing_url") or "", "seller_type": "Emlak Ofisi / Firma"})
            db.update_fsbo_lead_action(fid, "emlak_ofisi", "", assigned_to=uid)
            await _edit_channel_post(f"🏢 <b>Emlak Ofisi Arşivine Alındı</b> ({agent_name})")
            return True
        if action == "rem25":
            db.update_fsbo_lead_action(fid, "tekrar_ara", reminder_iso_from_days(25), assigned_to=uid)
            await _edit_channel_post(f"⏰ <b>+25 Gün Takibe Alındı</b> ({agent_name})")
            return True
        if action == "call":
            db.assign_fsbo_lead(fid, uid)
            re_kb = InlineKeyboardMarkup(
                [[InlineKeyboardButton("📞 Bilgileri Tekrar Getir", callback_data=f"chfsbo:call:{fid}")]]
            )
            await _edit_channel_post(f"📞 <b>Arıyor: {agent_name}</b>", reply_kb=re_kb)
            call_kb = _kb_for(
                uid,
                InlineKeyboardMarkup(
                    [
                        [
                            InlineKeyboardButton("✅ Görüşüldü (+15g)", callback_data=f"fsbo:rem:{fid}:15"),
                            InlineKeyboardButton("⏰ +25 Gün", callback_data=f"fsbo:rem:{fid}:25"),
                        ],
                        [
                            InlineKeyboardButton("➕ Portföye Çevir", callback_data=f"convert:fsbo:{fid}"),
                            InlineKeyboardButton("🚫 Olumsuz", callback_data=f"fsbo:st:{fid}:olumsuz"),
                        ],
                        [InlineKeyboardButton("💬 İtiraz Kartları", callback_data="fsbo:scripts")],
                    ]
                ),
            )
            sqm_str = _format_fsbo_sqm(it, lang=lang)
            call_text = (
                f"{ui_t(lang, f'📞 <b>ARAMA KARTI — FSBO #{fid}</b>', f'📞 <b>ANRUFKARTE — FSBO #{fid}</b>')}\n\n"
                f"📌 <b>{it.get('title') or it['owner_name']}</b>\n"
                f"👤 {ui_t(lang, 'İlan Sahibi', 'Anbieter')}: <b>{it.get('advertiser_name') or it['owner_name'] or '-'}</b>\n"
                f"📱 {ui_t(lang, 'Telefon', 'Telefon')}: <code>{it.get('phone') or '-'}</code>\n"
                f"💰 {ui_t(lang, 'Fiyat', 'Preis')}: <b>{format_price(it['price']) if it.get('price') else '-'}</b>\n"
                f"📍 {ui_t(lang, 'Konum', 'Lage')}: {it.get('district') or '-'}\n"
                + (f"📏 {sqm_str}\n" if sqm_str else "")
                + (f"📐 {it.get('specs_text')}\n" if it.get("specs_text") else "")
                + (f"🔗 {it['listing_url']}\n\n" if it.get("listing_url") else "\n")
                + "💬 <i>\"Merhaba, İmza GYO'dan arıyorum. Bölgenizde aktif alıcılarımız var, mülkünüz hâlâ güncel mi?\"</i>"
            )
            try:
                urls = _get_item_photo_urls(it)
                if len(urls) > 1:
                    try:
                        await context.bot.send_media_group(chat_id=uid, media=[InputMediaPhoto(media=u) for u in urls])
                    except Exception:
                        pass
                elif len(urls) == 1:
                    try:
                        await context.bot.send_photo(
                            chat_id=uid, photo=urls[0], caption=call_text[:1020], reply_markup=call_kb, parse_mode=ParseMode.HTML
                        )
                        return True
                    except Exception:
                        pass
                await context.bot.send_message(chat_id=uid, text=call_text, reply_markup=call_kb, parse_mode=ParseMode.HTML)
            except Exception as exc:
                logger.warning("FSBO arama kartı DM gönderilemedi (%s): %s", uid, exc)
            return True

    if data == "menu:fsbo":
        raw_due = db.list_fsbo_leads(only_due=True, limit=0)
        due, _ = db.filter_items_for_agent(
            uid_cur,
            raw_due,
            loc_field="district",
            unfinished_statuses={"yeni", "ulasilamadi", "tekrar_ara", "randevu"},
        )
        raw_new = db.list_fsbo_leads(status="yeni", exclude_agency=True, limit=0)
        unrev, _ = db.filter_items_for_agent(
            uid_cur,
            [x for x in raw_new if not db.is_agency_item(x)],
            loc_field="district",
            unfinished_statuses={"yeni"},
        )
        rows: List[List[InlineKeyboardButton]] = [
            [InlineKeyboardButton(f"🆕 İncelenmemiş FSBO'lar ({len(unrev)})", callback_data="fsbo:unreviewed")],
            [InlineKeyboardButton("🏘 Mahalle Mahalle Ara", callback_data="fsbo:nb_list")],
            [
                InlineKeyboardButton(f"⏰ Bugün Ara ({len(due)})", callback_data="fsbo:due"),
                InlineKeyboardButton("📋 Tümü", callback_data="fsbo:all"),
            ],
            [
                InlineKeyboardButton("🏢 Ofis Arşivi", callback_data="fsbo:agency"),
                InlineKeyboardButton("➕ Manuel Ekle", callback_data="fsbo:add"),
            ],
            [
                InlineKeyboardButton("💬 İtiraz Kartları", callback_data="fsbo:scripts"),
                InlineKeyboardButton("⬅️ Ana Menü", callback_data="menu:home"),
            ],
        ]
        mini_url = _get_mini_app_url(uid_cur)
        if mini_url:
            rows.insert(0, [InlineKeyboardButton("🚀 Mini App: FSBO Kartları", web_app=WebAppInfo(url=mini_url))])
        await _safe_edit_or_send(
            query,
            ui_t(
                lang,
                "📞 <b>FSBO & Takip CRM</b>\n\n"
                "• Tarayıcıdan ve sohbetten gelen tüm ilanlar doğrudan <b>🆕 İncelenmemiş FSBO</b> havuzuna gelir.\n"
                "• Emlak ofisleri otomatik olarak <b>🏢 Ofis Arşivi</b>ne ayrılır.",
                "📞 <b>FSBO & Wiedervorlage-CRM</b>\n\n"
                "• Alle Inserate aus Browser und Chat landen direkt im <b>🆕 Ungeprüfte FSBO</b>-Pool.\n"
                "• Maklerbüros werden automatisch im <b>🏢 Makler-Archiv</b> abgelegt.",
            ),
            context=context,
            reply_markup=InlineKeyboardMarkup(rows),
            parse_mode=ParseMode.HTML,
        )
        return True

    if data == "fsbo:nb_list":
        raw_leads = db.list_fsbo_leads(only_due=False, exclude_agency=True, limit=0)
        open_leads = [
            l for l in raw_leads
            if l.get("status") not in ("portfoye_donustu", "olumsuz", "emlak_ofisi", "yayinda_degil")
            and not db.is_agency_item(l)
        ]
        allowed, reg_info = db.filter_items_for_agent(
            uid_cur,
            open_leads,
            loc_field="district",
            unfinished_statuses={"yeni", "ulasilamadi", "tekrar_ara", "randevu"},
        )
        groups: Dict[str, List[Dict[str, Any]]] = {}
        for l in allowed:
            nb = _extract_nb_label(l.get("district") or "")
            groups.setdefault(nb, []).append(l)
        if not groups:
            await _safe_edit_or_send(
                query,
                ui_t(lang, "📞 Bölgenizde aranacak açık FSBO kaydı bulunmuyor.", "📞 Keine offenen FSBO-Einträge in Ihrem Gebiet."),
                context=context,
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ FSBO Menüsü", callback_data="menu:fsbo")]]),
            )
            return True
        nb_names = sorted(groups.keys(), key=lambda k: (-len(groups[k]), k))
        context.user_data["fsbo_nbs"] = nb_names
        rows = [
            [InlineKeyboardButton(f"🏘 {nb} ({len(groups[nb])} ilan)", callback_data=f"fsbo:walk:{idx}:0")]
            for idx, nb in enumerate(nb_names)
        ]
        rows.append([InlineKeyboardButton("⬅️ FSBO Menüsü", callback_data="menu:fsbo")])
        reg_note = ""
        if reg_info["my_regions"]:
            reg_note = ui_t(
                lang,
                f"\n📍 <i>Bölgeniz: {', '.join(reg_info['my_regions'])}</i>",
                f"\n📍 <i>Ihr Gebiet: {', '.join(reg_info['my_regions'])}</i>",
            )
        await _safe_edit_or_send(
            query,
            ui_t(
                lang,
                f"🏘 <b>FSBO Arama — Mahalle Seçin</b>{reg_note}\n\nHangi mahalledeki ilanları tek tek inceleyip aramak istersiniz?",
                f"🏘 <b>FSBO-Akquise — Stadtteil wählen</b>{reg_note}\n\nWelchen Stadtteil möchten Sie nacheinander durchgehen?",
            ),
            context=context,
            reply_markup=InlineKeyboardMarkup(rows),
            parse_mode=ParseMode.HTML,
        )
        return True

    if data.startswith("fsbo:walk:") or data.startswith("fsbo:wst:") or data.startswith("fsbo:wrem:"):
        parts = data.split(":")
        if data.startswith("fsbo:wst:"):
            _, _, fid_s, new_st, nb_idx_s, pos_s = parts
            fid, nb_idx, pos = int(fid_s), int(nb_idx_s), int(pos_s)
            if new_st == "emlak_ofisi":
                it = db.get_fsbo_lead(fid)
                if it:
                    db.upsert_fsbo_ingest({**it, "url": it.get("listing_url") or "", "seller_type": "Emlak Ofisi / Firma"})
            db.update_fsbo_lead_action(fid, new_st, "", assigned_to=uid_cur)
            pos += 1
        elif data.startswith("fsbo:wrem:"):
            _, _, fid_s, days_s, nb_idx_s, pos_s = parts
            fid, days, nb_idx, pos = int(fid_s), int(days_s), int(nb_idx_s), int(pos_s)
            st_val = "ulasilamadi" if days in (1, 3) else ("gorusuldu" if days == 15 else "tekrar_ara")
            db.update_fsbo_lead_action(fid, st_val, reminder_iso_from_days(days), assigned_to=uid_cur)
            pos += 1
        else:
            nb_idx, pos = int(parts[2]), int(parts[3])

        nb_names = context.user_data.get("fsbo_nbs", [])
        if not (0 <= nb_idx < len(nb_names)):
            await _safe_edit_or_send(
                query,
                ui_t(lang, "Mahalle listesi yenilendi.", "Stadtteilliste aktualisiert."),
                context=context,
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🏘 Mahalle Seç", callback_data="fsbo:nb_list")]]),
            )
            return True
        nb_name = nb_names[nb_idx]
        raw_leads = db.list_fsbo_leads(only_due=False, exclude_agency=True, limit=0)
        open_leads = [
            l for l in raw_leads
            if l.get("status") not in ("portfoye_donustu", "olumsuz", "emlak_ofisi", "yayinda_degil")
            and not db.is_agency_item(l)
        ]
        allowed, _ = db.filter_items_for_agent(
            uid_cur,
            open_leads,
            loc_field="district",
            unfinished_statuses={"yeni", "ulasilamadi", "tekrar_ara", "randevu"},
        )
        nb_leads = [l for l in allowed if _extract_nb_label(l.get("district") or "") == nb_name]
        if not nb_leads:
            await _safe_edit_or_send(
                query,
                ui_t(
                    lang,
                    f"🎉 <b>{nb_name}</b> mahallesindeki tüm açık FSBO aramaları tamamlandı!",
                    f"🎉 Alle offenen FSBO-Einträge in <b>{nb_name}</b> abgeschlossen!",
                ),
                context=context,
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🏘 Diğer Mahalleler", callback_data="fsbo:nb_list")]]),
                parse_mode=ParseMode.HTML,
            )
            return True
        pos = max(0, min(pos, len(nb_leads) - 1))
        l = nb_leads[pos]
        fid = l["id"]
        nav_row = []
        if pos > 0:
            nav_row.append(InlineKeyboardButton("⬅️ Önceki", callback_data=f"fsbo:walk:{nb_idx}:{pos - 1}"))
        nav_row.append(InlineKeyboardButton(f"{pos + 1} / {len(nb_leads)}", callback_data="noop"))
        if pos + 1 < len(nb_leads):
            nav_row.append(InlineKeyboardButton("Sonraki ➡️", callback_data=f"fsbo:walk:{nb_idx}:{pos + 1}"))
        kb = _kb_for(
            uid_cur,
            InlineKeyboardMarkup(
                [
                    [
                        InlineKeyboardButton("✅ Görüşüldü", callback_data=f"fsbo:wrem:{fid}:15:{nb_idx}:{pos}"),
                        InlineKeyboardButton("📵 Ulaşılamadı", callback_data=f"fsbo:wrem:{fid}:3:{nb_idx}:{pos}"),
                    ],
                    [
                        InlineKeyboardButton("⏰ +25 Gün Takip", callback_data=f"fsbo:wrem:{fid}:25:{nb_idx}:{pos}"),
                        InlineKeyboardButton("🚫 Olumsuz", callback_data=f"fsbo:wst:{fid}:olumsuz:{nb_idx}:{pos}"),
                    ],
                    [
                        InlineKeyboardButton("➕ Portföye Çevir", callback_data=f"convert:fsbo:{fid}"),
                        InlineKeyboardButton("🏢 Ofis Arşivi", callback_data=f"fsbo:wst:{fid}:emlak_ofisi:{nb_idx}:{pos}"),
                    ],
                    nav_row,
                    [
                        InlineKeyboardButton("💬 İtiraz", callback_data="fsbo:scripts"),
                        InlineKeyboardButton("🏘 Mahalleler", callback_data="fsbo:nb_list"),
                    ],
                ]
            ),
        )
        photos = _get_item_photo_urls(l)
        sqm_str = _format_fsbo_sqm(l, lang=lang)
        photo_note = f" | 📷 {len(photos)} foto" if len(photos) > 1 else ""
        title = l.get("title") or l["owner_name"]
        adv = l.get("advertiser_name") or l["owner_name"] or "-"
        off_note = ui_t(lang, "🔴 <i>İlan yayından kalkmış (arama fırsatı)</i>\n", "🔴 <i>Inserat offline (Akquise-Chance)</i>\n") if l.get("seller_type") == "Yayında Değil" else ""
        caption = (
            f"🏘 <b>{nb_name}</b> — FSBO <b>{pos + 1}/{len(nb_leads)}</b>{photo_note}\n\n"
            f"📌 <b>{title}</b>\n"
            + off_note
            + f"👤 <b>{adv}</b> | 📞 <code>{l['phone'] or '-'}</code>\n"
            f"🏠 {l['property_type']} | 💰 <b>{format_price(l['price']) if l['price'] else '-'}</b>\n"
            + (f"📏 {sqm_str}\n" if sqm_str else "")
            + f"📊 {fsbo_status_label(l['status'], lang)}\n"
            + (f"🔗 {l['listing_url']}" if l.get("listing_url") else f"📍 {l.get('district', '-')}")
        )
        await _send_card_with_optional_photo(query.message.chat_id, context, photos[0] if photos else "", caption, kb)
        return True

    if data in ("fsbo:unreviewed", "fsbo:due", "fsbo:all", "fsbo:agency"):
        only_due = data == "fsbo:due"
        if data == "fsbo:agency":
            leads = db.list_fsbo_leads(status="emlak_ofisi", exclude_agency=False, limit=30)
            reg_info = {"my_regions": []}
        else:
            if data == "fsbo:unreviewed":
                raw_leads = db.list_fsbo_leads(status="yeni", exclude_agency=True, limit=0)
            else:
                raw_leads = db.list_fsbo_leads(only_due=only_due, exclude_agency=True, limit=0)
            raw_leads = [x for x in raw_leads if not db.is_agency_item(x)]
            leads, reg_info = db.filter_items_for_agent(
                uid_cur,
                raw_leads,
                loc_field="district",
                unfinished_statuses={"yeni", "ulasilamadi", "tekrar_ara", "randevu"},
            )
        leads = leads[:20]
        if not leads:
            empty_msgs = {
                "fsbo:unreviewed": ui_t(lang, "🆕 İncelenmemiş yeni FSBO ilanı kalmadı!", "🆕 Keine ungeprüften FSBO-Inserate mehr!"),
                "fsbo:due": ui_t(lang, "⏰ Bugün aranacak zamanı gelen FSBO kaydı yok!", "⏰ Heute keine fälligen FSBO-Rückrufe!"),
                "fsbo:agency": ui_t(lang, "🏢 Emlak ofisi arşivinde kayıt yok.", "🏢 Keine Einträge im Makler-Archiv."),
                "fsbo:all": ui_t(lang, "📋 Görüntülenecek FSBO kaydı yok.", "📋 Keine FSBO-Einträge vorhanden."),
            }
            await _safe_edit_or_send(
                query,
                empty_msgs[data],
                context=context,
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ FSBO Menüsü", callback_data="menu:fsbo")]]),
            )
            return True
        buttons = [
            [
                InlineKeyboardButton(
                    f"{(l.get('title') or l['owner_name'])[:28]} • {format_price(l['price']) if l.get('price') else '-'}",
                    callback_data=f"fsbo:view:{l['id']}",
                )
            ]
            for l in leads
        ]
        buttons.append([InlineKeyboardButton("⬅️ FSBO Menüsü", callback_data="menu:fsbo")])
        titles = {
            "fsbo:unreviewed": ui_t(lang, f"🆕 <b>İncelenmemiş FSBO'lar ({len(leads)})</b>", f"🆕 <b>Ungeprüfte FSBOs ({len(leads)})</b>"),
            "fsbo:due": ui_t(lang, f"⏰ <b>Bugün Aranacaklar ({len(leads)})</b>", f"⏰ <b>Heute fällig ({len(leads)})</b>"),
            "fsbo:agency": ui_t(lang, f"🏢 <b>Emlak Ofisi Arşivi ({len(leads)})</b>", f"🏢 <b>Makler-Archiv ({len(leads)})</b>"),
            "fsbo:all": ui_t(lang, f"📋 <b>Tüm FSBO Kayıtları ({len(leads)})</b>", f"📋 <b>Alle FSBO-Einträge ({len(leads)})</b>"),
        }
        title = titles[data]
        if reg_info.get("my_regions"):
            title += ui_t(lang, f"\n<i>📍 Bölgeniz: {', '.join(reg_info['my_regions'])}</i>", f"\n<i>📍 Ihr Gebiet: {', '.join(reg_info['my_regions'])}</i>")
        await _safe_edit_or_send(query, title, context=context, reply_markup=InlineKeyboardMarkup(buttons), parse_mode=ParseMode.HTML)
        return True

    if data.startswith("fsbo:claim:"):
        fid = int(data.split(":")[2])
        db.assign_fsbo_lead(fid, uid_cur)
        data = f"fsbo:view:{fid}"

    if data.startswith("fsbo:restore:"):
        fid = int(data.split(":")[2])
        it = db.get_fsbo_lead(fid)
        if it:
            db.upsert_fsbo_ingest({**it, "url": it.get("listing_url") or "", "seller_type": "Sahibinden"})
            db.update_fsbo_lead_action(fid, "yeni", "", assigned_to=uid_cur)
        data = f"fsbo:view:{fid}"

    if data.startswith("fsbo:to_agency:"):
        fid = int(data.split(":")[2])
        it = db.get_fsbo_lead(fid)
        if it:
            db.upsert_fsbo_ingest({**it, "url": it.get("listing_url") or "", "seller_type": "Emlak Ofisi / Firma"})
            db.update_fsbo_lead_action(fid, "emlak_ofisi", "", assigned_to=uid_cur)
        await _safe_edit_or_send(
            query,
            ui_t(lang, "🏢 Kayıt <b>Emlak Ofisi Arşivi</b>ne taşındı.", "🏢 Eintrag ins <b>Makler-Archiv</b> verschoben."),
            context=context,
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ FSBO Menüsü", callback_data="menu:fsbo")]]),
            parse_mode=ParseMode.HTML,
        )
        return True

    if data.startswith("fsbo:view:"):
        fid = int(data.split(":")[2])
        l = db.get_fsbo_lead(fid)
        if not l:
            await _safe_edit_or_send(
                query,
                ui_t(lang, "FSBO kaydı bulunamadı.", "FSBO-Eintrag nicht gefunden."),
                context=context,
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ FSBO Menüsü", callback_data="menu:fsbo")]]),
            )
            return True
        assigned_id = int(l.get("assigned_to") or 0)
        if assigned_id:
            ag = db.get_agent(assigned_id)
            owner_lbl = ag["full_name"] if ag else str(assigned_id)
        else:
            owner_lbl = ui_t(lang, "🔓 Ortak Havuz", "🔓 Offener Pool")
        rows: List[List[InlineKeyboardButton]] = []
        if l.get("status") == "emlak_ofisi":
            rows.append([InlineKeyboardButton("↩️ FSBO'ya Geri Al", callback_data=f"fsbo:restore:{fid}")])
        else:
            rows.extend(
                [
                    [
                        InlineKeyboardButton("⏰ +3 Gün", callback_data=f"fsbo:rem:{fid}:3"),
                        InlineKeyboardButton("⏰ +7 Gün", callback_data=f"fsbo:rem:{fid}:7"),
                        InlineKeyboardButton("⏰ +25 Gün", callback_data=f"fsbo:rem:{fid}:25"),
                    ],
                    [
                        InlineKeyboardButton("📅 Randevu", callback_data=f"fsbo:st:{fid}:randevu"),
                        InlineKeyboardButton("📵 Ulaşılamadı", callback_data=f"fsbo:st:{fid}:ulasilamadi"),
                        InlineKeyboardButton("🚫 Olumsuz", callback_data=f"fsbo:st:{fid}:olumsuz"),
                    ],
                    [
                        InlineKeyboardButton("➕ Portföye Çevir", callback_data=f"convert:fsbo:{fid}"),
                        InlineKeyboardButton("🏢 Ofis Arşivi", callback_data=f"fsbo:to_agency:{fid}"),
                    ],
                ]
            )
        if not assigned_id and l.get("status") != "emlak_ofisi":
            rows.insert(0, [InlineKeyboardButton("🙋‍♂️ Bana Ata", callback_data=f"fsbo:claim:{fid}")])
        rows.append(
            [
                InlineKeyboardButton("💬 İtiraz", callback_data="fsbo:scripts"),
                InlineKeyboardButton("⬅️ FSBO", callback_data="menu:fsbo"),
            ]
        )
        sqm_str = _format_fsbo_sqm(l, lang=lang)
        photos = _get_item_photo_urls(l)
        off_note = ui_t(lang, "🔴 <i>İlan yayından kalkmış (arama fırsatı)</i>\n", "🔴 <i>Inserat offline (Akquise-Chance)</i>\n") if l.get("seller_type") == "Yayında Değil" else ""
        await _safe_edit_or_send(
            query,
            f"📞 <b>FSBO #{fid}</b>\n\n"
            f"📌 <b>{l.get('title') or l['owner_name']}</b>\n"
            + off_note
            + f"👤 <b>{l.get('advertiser_name') or l['owner_name']}</b> | 📞 <code>{l['phone'] or '-'}</code>\n"
            f"🏠 {l['property_type']} | 💰 <b>{format_price(l['price']) if l['price'] else '-'}</b>\n"
            + (f"📏 {sqm_str} | 📷 {len(photos)} foto\n" if sqm_str or photos else "")
            + f"📊 {fsbo_status_label(l['status'], lang)} | 🎯 {owner_lbl}\n"
            + ui_t(
                lang,
                f"⏰ Takip: <b>{l['next_call_at'][:10] if l['next_call_at'] else 'Yok'}</b>\n",
                f"⏰ Wiedervorlage: <b>{l['next_call_at'][:10] if l['next_call_at'] else 'Keine'}</b>\n",
            )
            + (f"🔗 {l['listing_url']}" if l.get("listing_url") else f"📍 {l.get('district', '-')}"),
            context=context,
            reply_markup=InlineKeyboardMarkup(rows),
            parse_mode=ParseMode.HTML,
        )
        return True

    if data.startswith("fsbo:rem:"):
        _, _, fid_s, days_s = data.split(":")
        fid, days = int(fid_s), int(days_s)
        iso = reminder_iso_from_days(days)
        st = "gorusuldu" if days == 15 else "tekrar_ara"
        db.update_fsbo_lead_action(fid, st, iso, assigned_to=uid_cur)
        await _safe_edit_or_send(
            query,
            ui_t(
                lang,
                f"⏰ Hatırlatma <b>{days} gün sonraya ({iso[:10]})</b> kuruldu!",
                f"⏰ Erinnerung auf <b>+{days} Tage ({iso[:10]})</b> gesetzt!",
            ),
            context=context,
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Kayda Dön", callback_data=f"fsbo:view:{fid}")]]),
            parse_mode=ParseMode.HTML,
        )
        return True

    if data.startswith("fsbo:st:"):
        _, _, fid_s, new_st = data.split(":")
        fid = int(fid_s)
        db.update_fsbo_lead_action(fid, new_st, "" if new_st == "olumsuz" else reminder_iso_from_days(1), assigned_to=uid_cur)
        await _safe_edit_or_send(
            query,
            ui_t(
                lang,
                f"✅ Durum <b>{fsbo_status_label(new_st, lang)}</b> olarak güncellendi!",
                f"✅ Status auf <b>{fsbo_status_label(new_st, lang)}</b> aktualisiert!",
            ),
            context=context,
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Kayda Dön", callback_data=f"fsbo:view:{fid}")]]),
            parse_mode=ParseMode.HTML,
        )
        return True

    if data == "fsbo:scripts":
        kb = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("🚫 \"Emlakçıyla çalışmıyorum\"", callback_data="fsbo:sc:no_agency")],
                [InlineKeyboardButton("💰 \"Komisyon vermek istemiyorum\"", callback_data="fsbo:sc:commission")],
                [InlineKeyboardButton("🏠 \"Önce kendim deneyeceğim\"", callback_data="fsbo:sc:try_myself")],
                [InlineKeyboardButton("⏰ 25. Gün / Süre Dolarken", callback_data="fsbo:sc:expiring")],
                [InlineKeyboardButton("⬅️ FSBO", callback_data="menu:fsbo")],
            ]
        )
        await _safe_edit_or_send(
            query,
            ui_t(lang, "💬 Hangi itiraz / senaryo kartını açmak istersiniz?", "💬 Welchen Gesprächsleitfaden möchten Sie öffnen?"),
            context=context,
            reply_markup=kb,
        )
        return True

    if data.startswith("fsbo:sc:"):
        key = data.split(":")[2]
        await _safe_edit_or_send(
            query,
            OBJECTION_CARDS.get(key, "Kart bulunamadı."),
            context=context,
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Kartlar", callback_data="fsbo:scripts")]]),
            parse_mode=ParseMode.HTML,
        )
        return True

    return False
