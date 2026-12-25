from __future__ import annotations

from telegram import Update
from telegram.ext import ContextTypes

from office.cb_fsbo import handle_fsbo_callbacks


async def handle_review_callbacks(query, data: str, update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Eski Telegram mesajlarındaki inceleme butonlarını doğrudan FSBO akışına yönlendirir."""
    if data == "menu:review" or data.startswith("rev:list:"):
        if data == "rev:list:emlak_ofisi":
            return await handle_fsbo_callbacks(query, "fsbo:agency", update, context)
        if data == "rev:list:yeni":
            return await handle_fsbo_callbacks(query, "fsbo:unreviewed", update, context)
        return await handle_fsbo_callbacks(query, "menu:fsbo", update, context)

    if data == "rev:nb_list":
        return await handle_fsbo_callbacks(query, "fsbo:nb_list", update, context)

    if data.startswith("rev:view:") or data.startswith("rev:claim:") or data.startswith("rev:to_fsbo:"):
        fid = int(data.split(":")[2])
        return await handle_fsbo_callbacks(query, f"fsbo:view:{fid}", update, context)

    if data.startswith("rev:fsbo_save:"):
        _, _, fid_s, days_s = data.split(":")
        return await handle_fsbo_callbacks(query, f"fsbo:rem:{fid_s}:{days_s}", update, context)

    if data.startswith("rev:st:"):
        _, _, fid_s, st = data.split(":")
        mapped = "olumsuz" if st == "uygun_degil" else ("gorusuldu" if st == "arandi" else st)
        return await handle_fsbo_callbacks(query, f"fsbo:st:{fid_s}:{mapped}", update, context)

    if data.startswith("chrev:"):
        _, action, fid_s = data.split(":")
        act_map = {"call": "call", "skip": "drop", "agency": "agency", "fsbo": "rem25"}
        return await handle_fsbo_callbacks(query, f"chfsbo:{act_map.get(action, 'call')}:{fid_s}", update, context)

    return False
