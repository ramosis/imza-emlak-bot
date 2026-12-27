from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional


class MusicAndAnalyticsMixin:
    # -------------------- TELİFSİZ REELS MÜZİKLERİ (ZERO-DISK) --------------------
    def upsert_music_track(
        self,
        title: str,
        telegram_file_id: str,
        channel_message_id: int = 0,
        duration: int = 0,
        is_default: bool = False,
        added_by: int = 0,
    ) -> Dict[str, Any]:
        now = datetime.now().isoformat(timespec="seconds")
        clean_title = (title or "Reels Fon Müziği").strip()[:100]
        fid = (telegram_file_id or "").strip()
        if not fid:
            raise ValueError("telegram_file_id gerekli")
        with self.connect() as conn:
            existing = conn.execute(
                "SELECT * FROM music_tracks WHERE telegram_file_id = ?",
                (fid,),
            ).fetchone()
            if existing:
                conn.execute(
                    "UPDATE music_tracks SET title = ?, duration = COALESCE(NULLIF(?, 0), duration), channel_message_id = COALESCE(NULLIF(?, 0), channel_message_id) WHERE id = ?",
                    (clean_title, int(duration or 0), int(channel_message_id or 0), existing["id"]),
                )
                row = conn.execute("SELECT * FROM music_tracks WHERE id = ?", (existing["id"],)).fetchone()
                return dict(row)

            cnt = conn.execute("SELECT COUNT(*) FROM music_tracks").fetchone()[0]
            make_def = 1 if (is_default or cnt == 0) else 0
            if make_def:
                conn.execute("UPDATE music_tracks SET is_default = 0")
            cur = conn.execute(
                """
                INSERT INTO music_tracks (title, telegram_file_id, channel_message_id, duration, is_default, added_by, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (clean_title, fid, int(channel_message_id or 0), int(duration or 0), make_def, int(added_by or 0), now),
            )
            row = conn.execute("SELECT * FROM music_tracks WHERE id = ?", (cur.lastrowid,)).fetchone()
            return dict(row)

    def list_music_tracks(self, limit: int = 30) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM music_tracks ORDER BY is_default DESC, id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_music_track(self, track_id: int) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM music_tracks WHERE id = ?", (int(track_id),)).fetchone()
            return dict(row) if row else None

    def get_default_music_track(self) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM music_tracks WHERE is_default = 1 ORDER BY id DESC LIMIT 1"
            ).fetchone()
            if not row:
                row = conn.execute("SELECT * FROM music_tracks ORDER BY id DESC LIMIT 1").fetchone()
            return dict(row) if row else None

    def set_default_music_track(self, track_id: int) -> None:
        with self.connect() as conn:
            conn.execute("UPDATE music_tracks SET is_default = 0")
            conn.execute("UPDATE music_tracks SET is_default = 1 WHERE id = ?", (int(track_id),))

    def delete_music_track(self, track_id: int) -> None:
        with self.connect() as conn:
            row = conn.execute("SELECT is_default FROM music_tracks WHERE id = ?", (int(track_id),)).fetchone()
            conn.execute("DELETE FROM music_tracks WHERE id = ?", (int(track_id),))
            if row and row["is_default"]:
                nxt = conn.execute("SELECT id FROM music_tracks ORDER BY id DESC LIMIT 1").fetchone()
                if nxt:
                    conn.execute("UPDATE music_tracks SET is_default = 1 WHERE id = ?", (nxt["id"],))

    # -------------------- UYGULAMA AYARLARI & HAFTALIK PERFORMANS --------------------
    def get_app_setting(self, key: str, default: str = "") -> str:
        with self.connect() as conn:
            row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
            return str(row["value"]) if row else default

    def set_app_setting(self, key: str, value: str) -> None:
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO app_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, str(value or "")),
            )

    def log_fsbo_activity(
        self,
        fsbo_id: int,
        agent_id: int,
        action: str,
        status_after: str = "",
    ) -> None:
        if not fsbo_id:
            return
        now = datetime.now().isoformat(timespec="seconds")
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO fsbo_activity_log (fsbo_id, agent_id, action, status_after, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (int(fsbo_id), int(agent_id or 0), action, status_after, now),
            )

    def get_weekly_performance(self, days: int = 7) -> Dict[str, Any]:
        cutoff = (datetime.now() - timedelta(days=max(1, int(days)))).isoformat(timespec="seconds")
        with self.connect() as conn:
            agents = {
                int(r["telegram_user_id"]): dict(r)
                for r in conn.execute("SELECT * FROM agents").fetchall()
            }
            stats_by_agent: Dict[int, Dict[str, Any]] = {}

            def _ensure(uid: int) -> Dict[str, Any]:
                if uid not in stats_by_agent:
                    ag = agents.get(uid) or {}
                    stats_by_agent[uid] = {
                        "agent_id": uid,
                        "full_name": ag.get("full_name") or (f"Danışman #{uid}" if uid else "Sistem"),
                        "fsbo_actions": 0,
                        "contacted": 0,
                        "unreachable": 0,
                        "appointments": 0,
                        "agency_filtered": 0,
                        "props_added": 0,
                        "props_sold": 0,
                        "reqs_added": 0,
                    }
                return stats_by_agent[uid]

            for uid, ag in agents.items():
                if ag.get("status") == "approved":
                    _ensure(uid)

            act_rows = conn.execute(
                "SELECT agent_id, action, status_after FROM fsbo_activity_log WHERE created_at >= ?",
                (cutoff,),
            ).fetchall()
            for r in act_rows:
                uid = int(r["agent_id"] or 0)
                if not uid:
                    continue
                row = _ensure(uid)
                st = (r["status_after"] or "").strip()
                act = (r["action"] or "").strip()
                if act != "assign":
                    row["fsbo_actions"] += 1
                if st == "gorusuldu":
                    row["contacted"] += 1
                elif st == "ulasilamadi":
                    row["unreachable"] += 1
                elif st == "randevu":
                    row["appointments"] += 1
                elif st == "emlak_ofisi":
                    row["agency_filtered"] += 1

            prop_rows = conn.execute(
                "SELECT created_by, status FROM properties WHERE created_at >= ?",
                (cutoff,),
            ).fetchall()
            for r in prop_rows:
                uid = int(r["created_by"] or 0)
                row = _ensure(uid)
                row["props_added"] += 1
                if r["status"] == "satildi":
                    row["props_sold"] += 1

            req_rows = conn.execute(
                "SELECT created_by FROM client_requests WHERE created_at >= ?",
                (cutoff,),
            ).fetchall()
            for r in req_rows:
                uid = int(r["created_by"] or 0)
                if uid:
                    _ensure(uid)["reqs_added"] += 1

        advisors = sorted(
            stats_by_agent.values(),
            key=lambda x: (
                x["appointments"] * 5 + x["props_added"] * 4 + x["contacted"] * 2 + x["fsbo_actions"],
                x["full_name"],
            ),
            reverse=True,
        )
        totals = {
            k: sum(a[k] for a in advisors)
            for k in (
                "fsbo_actions",
                "contacted",
                "unreachable",
                "appointments",
                "agency_filtered",
                "props_added",
                "props_sold",
                "reqs_added",
            )
        }
        return {"days": days, "cutoff": cutoff, "totals": totals, "advisors": advisors}
