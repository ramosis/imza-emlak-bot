"""
Geriye dönük uyumlu cephe (facade) modülü.
Gerçek implementasyon `services/market/` alt modüllerindedir:
- `services.market.sqm_and_rows`: Net/Brüt m² normalizasyonu, satır önbelleği, yaş/hook çıkarımı
- `services.market.benchmarks`: Mahalle benchmark'ları ve toplu FSBO değerleme güncelleme
- `services.market.index_radar`: Kütahya Piyasa Radarı (endeks, amortisman, harita pinleri)
- `services.market.agency_scorecard`: Emlak Firması Karnesi (ilanda kalma süresi, indirim/artış davranışı)
- `services.market.valuation`: Hızlı Değerleme & Emsal Motoru (sokak yürüyüşü, enflasyon, ısı hücreleri)
"""

from __future__ import annotations

from services.market.agency_scorecard import compute_agency_scorecard
from services.market.benchmarks import (
    build_market_benchmarks,
    evaluate_item_vs_market,
    refresh_all_fsbo_valuations,
    refresh_fsbo_valuations_for_ids,
    refresh_single_fsbo_valuation,
)
from services.market.index_radar import compute_market_index
from services.market.sqm_and_rows import (
    AGE_BUCKET_LABELS,
    KUTAHYA_NEIGHBORHOOD_CENTERS,
    RESIDENTIAL_NET_TO_GROSS,
    _BENCH_CACHE,
    _BENCH_TTL_SEC,
    _COMMERCIAL_SQM_TYPES,
    _LAND_TYPES,
    _MARKET_ROWS_CACHE,
    _RESIDENTIAL_SQM_TYPES,
    _STALE_BENCH_CACHE,
    _area_band_ok,
    _classify_fsbo_source,
    _collect_market_rows,
    _extract_effective_sqm,
    _haversine_m,
    _nearest_kutahya_neighborhood,
    _percentile,
    _valid_pps,
    classify_age_bucket,
    classify_age_fine,
    detect_in_site,
    extract_sqm_info,
    invalidate_market_cache,
)
from services.market.valuation import (
    _ISOCHRONE_CACHE,
    _amort_years_for,
    _apply_inflation_to_row,
    _build_nb_cells,
    _fetch_walking_isochrone,
    _point_in_geojson,
    _point_in_ring,
    _rent_medians,
    valuate_property,
)

__all__ = [
    "AGE_BUCKET_LABELS",
    "KUTAHYA_NEIGHBORHOOD_CENTERS",
    "RESIDENTIAL_NET_TO_GROSS",
    "build_market_benchmarks",
    "classify_age_bucket",
    "classify_age_fine",
    "compute_agency_scorecard",
    "compute_market_index",
    "detect_in_site",
    "evaluate_item_vs_market",
    "extract_sqm_info",
    "invalidate_market_cache",
    "refresh_all_fsbo_valuations",
    "refresh_fsbo_valuations_for_ids",
    "refresh_single_fsbo_valuation",
    "valuate_property",
]
