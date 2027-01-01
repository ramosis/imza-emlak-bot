from __future__ import annotations

import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from services.normalizer import (
    normalize_listing_type,
    normalize_neighborhood,
    normalize_property_type,
)
from services.market.sqm_and_rows import (
    AGE_BUCKET_LABELS,
    _BENCH_CACHE,
    _BENCH_TTL_SEC,
    _STALE_BENCH_CACHE,
    _collect_market_rows,
    _db_market_sig,
    _extract_age_fine_from_row,
    _extract_age_from_row,
    _percentile,
    _valid_pps,
    extract_sqm_info,
)


def build_market_benchmarks(
    db_obj: Any, sqm_mode: str = "net", days: int = 90, max_stale_sec: float = 0.0
) -> Dict[Tuple[str, ...], Tuple[int, int, int, int]]:
    """
    Her (listing_type, property_type, neighborhood, age) ve genel (listing_type, property_type, neighborhood)
    kümesi için (medyan_tl_m2, örneklem_sayısı, p25_tl_m2, p75_tl_m2) haritası üretir (300sn önbellekli).
    """
    now_t = time.monotonic()
    skey = (str(getattr(db_obj, "db_path", "")), sqm_mode, int(days))
    if max_stale_sec > 0.0:
        stale_hit = _STALE_BENCH_CACHE.get(skey)
        if stale_hit and (now_t - stale_hit[0]) < max_stale_sec:
            return stale_hit[1]

    with db_obj.connect() as conn:
        sig = _db_market_sig(conn)
    ckey = (str(getattr(db_obj, "db_path", "")), sqm_mode, int(days), sig)
    hit = _BENCH_CACHE.get(ckey)
    if hit and (now_t - hit[0]) < _BENCH_TTL_SEC:
        _STALE_BENCH_CACHE[skey] = hit
        return hit[1]

    rows = _collect_market_rows(db_obj, sqm_mode=sqm_mode, days=days, need_hooks=False)
    if not rows and days > 0:
        rows = _collect_market_rows(db_obj, sqm_mode=sqm_mode, days=0, need_hooks=False)
    buckets: Dict[Tuple[str, ...], List[int]] = {}
    for row in rows:
        nb = row["neighborhood"]
        if not nb:
            continue
        lt = row["listing_type"]
        pt = row["property_type"]
        buckets.setdefault((lt, pt, nb), []).append(row["pps"])
        if row["age_bucket"]:
            buckets.setdefault((lt, pt, nb, row["age_bucket"]), []).append(row["pps"])
        if row.get("age_fine") and row["age_fine"] != row["age_bucket"]:
            buckets.setdefault((lt, pt, nb, row["age_fine"]), []).append(row["pps"])
    res: Dict[Tuple[str, ...], Tuple[int, int, int, int]] = {}
    for k, vals in buckets.items():
        if not vals:
            continue
        sv = sorted(vals)
        res[k] = (
            _percentile(sv, 0.50),
            len(sv),
            _percentile(sv, 0.25),
            _percentile(sv, 0.75),
        )
    if len(_BENCH_CACHE) > 24:
        _BENCH_CACHE.clear()
    _BENCH_CACHE[ckey] = (now_t, res)
    if len(_STALE_BENCH_CACHE) > 24:
        _STALE_BENCH_CACHE.clear()
    _STALE_BENCH_CACHE[skey] = (now_t, res)
    return res


def evaluate_item_vs_market(
    item: Dict[str, Any],
    benchmarks: Dict[Tuple[str, ...], Tuple[int, ...]],
    sqm_mode: str = "net",
) -> Optional[Dict[str, Any]]:
    """Tek bir FSBO veya Portföy kaydını bulunduğu bölge (+ yaş segmenti) medyan m² değeriyle kıyaslar ve TL tahmini bandı döner."""
    price = int(item.get("price") or 0)
    pt = normalize_property_type(str(item.get("property_type") or "Daire"))
    sqm, sqm_kind = extract_sqm_info(item, sqm_mode, pt=pt)
    if price <= 0 or sqm < 15:
        return None
    blob = f"{item.get('listing_type') or ''} {item.get('listing_url') or item.get('url') or ''} {item.get('title') or ''}"
    lt = normalize_listing_type(blob, price) or "satilik"
    pps = float(price) / float(sqm)
    if not _valid_pps(pps, lt, pt):
        return None
    nb = normalize_neighborhood(
        str(item.get("neighborhood_std") or item.get("neighborhood") or "")
    )
    if not nb and item.get("location_text"):
        parts = [p.strip() for p in str(item["location_text"]).split("/") if p.strip()]
        if len(parts) >= 3:
            nb = normalize_neighborhood(parts[-1])
    if not nb:
        return None
    age_f = _extract_age_fine_from_row(item)
    age_b = _extract_age_from_row(item)

    bench = None
    bench_label = nb
    if age_f and (lt, pt, nb, age_f) in benchmarks and benchmarks[(lt, pt, nb, age_f)][1] >= 2:
        bench = benchmarks[(lt, pt, nb, age_f)]
        bench_label = f"{nb} • {AGE_BUCKET_LABELS.get(age_f, age_f)}"
    elif age_b and (lt, pt, nb, age_b) in benchmarks and benchmarks[(lt, pt, nb, age_b)][1] >= 2:
        bench = benchmarks[(lt, pt, nb, age_b)]
        bench_label = f"{nb} • {AGE_BUCKET_LABELS.get(age_b, age_b)}"
    elif (lt, pt, nb) in benchmarks and benchmarks[(lt, pt, nb)][1] >= 2:
        bench = benchmarks[(lt, pt, nb)]
    if not bench:
        return None

    bench_med = int(bench[0])
    cnt = int(bench[1])
    bench_p25 = int(bench[2]) if len(bench) >= 4 else int(round(bench_med * 0.90))
    bench_p75 = int(bench[3]) if len(bench) >= 4 else int(round(bench_med * 1.10))
    if bench_med <= 0:
        return None
    delta_pct = round(((pps - bench_med) / bench_med) * 100.0)
    band = "deal" if delta_pct <= -12 else ("high" if delta_pct >= 15 else "fair")

    def _rnd(v: float) -> int:
        if lt in ("kiralik", "gunluk_kiralik"):
            return int(round(v / 500.0) * 500)
        return int(round(v / 10_000.0) * 10_000)

    return {
        "price_per_sqm": int(round(pps)),
        "bench_median_m2": bench_med,
        "sqm_kind": sqm_kind,
        "delta_pct": int(delta_pct),
        "band": band,
        "bench_label": bench_label,
        "sample_count": cnt,
        "est_value_low": _rnd(bench_p25 * sqm),
        "est_value_mid": _rnd(bench_med * sqm),
        "est_value_high": _rnd(bench_p75 * sqm),
    }


def refresh_single_fsbo_valuation(db_obj: Any, fsbo_id: int) -> bool:
    """Tek bir FSBO kaydının tahmini değer kolonlarını önbellekli benchmark ile hesaplayıp DB'ye yazar."""
    try:
        with db_obj.connect() as conn:
            row = conn.execute("SELECT * FROM fsbo_leads WHERE id = ?", (int(fsbo_id),)).fetchone()
            if not row:
                return False
            d = dict(row)
        bench = build_market_benchmarks(db_obj, max_stale_sec=300.0)
        ev = evaluate_item_vs_market(d, bench)
        now = datetime.now().isoformat(timespec="seconds")
        with db_obj.connect() as conn:
            if ev:
                lbl = f"{ev['bench_label']} (n={ev['sample_count']})"
                conn.execute(
                    """
                    UPDATE fsbo_leads
                    SET est_value_low = ?, est_value_mid = ?, est_value_high = ?,
                        est_delta_pct = ?, est_bench_label = ?, est_updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        int(ev["est_value_low"]),
                        int(ev["est_value_mid"]),
                        int(ev["est_value_high"]),
                        int(ev["delta_pct"]),
                        lbl,
                        now,
                        int(fsbo_id),
                    ),
                )
            else:
                conn.execute(
                    """
                    UPDATE fsbo_leads
                    SET est_value_low = 0, est_value_mid = 0, est_value_high = 0,
                        est_delta_pct = 0, est_bench_label = '', est_updated_at = ?
                    WHERE id = ?
                    """,
                    (now, int(fsbo_id)),
                )
        return True
    except Exception:
        return False


def refresh_fsbo_valuations_for_ids(db_obj: Any, fsbo_ids: List[int]) -> int:
    """Verilen FSBO ID listesinin tahmini değer kolonlarını tek benchmark + tek transaction ile günceller."""
    clean_ids = sorted({int(x) for x in fsbo_ids if int(x or 0) > 0})
    if not clean_ids:
        return 0
    bench = build_market_benchmarks(db_obj, max_stale_sec=300.0)
    now = datetime.now().isoformat(timespec="seconds")
    updated = 0
    placeholders = ",".join("?" for _ in clean_ids)
    with db_obj.connect() as conn:
        rows = conn.execute(
            f"SELECT * FROM fsbo_leads WHERE id IN ({placeholders}) AND price > 0",
            clean_ids,
        ).fetchall()
        for r in rows:
            d = dict(r)
            ev = evaluate_item_vs_market(d, bench)
            if ev:
                lbl = f"{ev['bench_label']} (n={ev['sample_count']})"
                conn.execute(
                    """
                    UPDATE fsbo_leads
                    SET est_value_low = ?, est_value_mid = ?, est_value_high = ?,
                        est_delta_pct = ?, est_bench_label = ?, est_updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        int(ev["est_value_low"]),
                        int(ev["est_value_mid"]),
                        int(ev["est_value_high"]),
                        int(ev["delta_pct"]),
                        lbl,
                        now,
                        int(d["id"]),
                    ),
                )
                updated += 1
    return updated


def refresh_all_fsbo_valuations(db_obj: Any) -> int:
    """Tüm açık FSBO kayıtlarının tahmini değer kolonlarını tek seferde topluca günceller (haftalık görev)."""
    _BENCH_CACHE.clear()
    bench = build_market_benchmarks(db_obj)
    now = datetime.now().isoformat(timespec="seconds")
    updated = 0
    with db_obj.connect() as conn:
        rows = conn.execute(
            "SELECT * FROM fsbo_leads WHERE status NOT IN ('yayinda_degil', 'portfoye_donustu') AND price > 0"
        ).fetchall()
        for r in rows:
            d = dict(r)
            ev = evaluate_item_vs_market(d, bench)
            if ev:
                lbl = f"{ev['bench_label']} (n={ev['sample_count']})"
                conn.execute(
                    """
                    UPDATE fsbo_leads
                    SET est_value_low = ?, est_value_mid = ?, est_value_high = ?,
                        est_delta_pct = ?, est_bench_label = ?, est_updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        int(ev["est_value_low"]),
                        int(ev["est_value_mid"]),
                        int(ev["est_value_high"]),
                        int(ev["delta_pct"]),
                        lbl,
                        now,
                        int(d["id"]),
                    ),
                )
                updated += 1
    return updated


