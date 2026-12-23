from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import networkx as nx

from services.normalizer import normalize_neighborhood, tr_norm

EDGE_ADJACENT = "ADJACENT"
EDGE_SIMILAR_PROFILE = "SIMILAR_PROFILE"
EDGE_SAME_CATCHMENT = "SAME_CATCHMENT"
EDGE_SAME_DEVELOPMENT_WAVE = "SAME_DEVELOPMENT_WAVE"

HEAT_MAP_FLAGS = (
    "rental-price-heat-map",
    "sale-price-heat-map",
    "building-age-heat-map",
    "floor-count-heat-map",
    "sale-density-heat-map",
    "rental-density-heat-map",
)


@dataclass
class NeighborhoodNode:
    id: str
    population: int = 0
    area_km2: float = 0.0
    socio_economic: str = ""
    housing_type: str = "Daire"
    development: str = "olgun"
    price_band: str = "mid"
    functional_zone: str = "merkezi"
    hospital_catchment: bool = False
    civic_catchment: bool = False
    university_catchment: bool = False
    osb_proximity: str = "none"  # none | core | adjacent
    heat_map_flags: Tuple[str, ...] = field(default_factory=lambda: HEAT_MAP_FLAGS)

    @property
    def density(self) -> float:
        if self.population > 0 and self.area_km2 > 0:
            return self.population / self.area_km2
        return 0.0

    @property
    def density_factor(self) -> float:
        d = self.density
        if d <= 0:
            # Yoğunluk verisi eksik olgun merkezî mahalleler için muhafazakâr varsayılan
            if self.functional_zone == "merkezi":
                return 0.45
            if self.functional_zone in ("sanayi_cevresi", "koy"):
                return 0.05
            return 0.20
        return min(1.0, round(d / 32250.0, 4))


def _seed_nodes() -> List[NeighborhoodNode]:
    return [
        NeighborhoodNode("Dumlupınar", 22644, 0.702, "middle", "Daire", "olgun", "mid", "merkezi"),
        NeighborhoodNode("Zafertepe", 14050, 3.038, "low", "Daire", "yeni_gelisen", "mid-luxury", "yeni_konut", hospital_catchment=True, university_catchment=True),
        NeighborhoodNode("Akkent", 12980, 8.138, "low-middle", "Daire (TOKİ)", "yeni_gelisen", "affordable-mid", "yeni_konut", civic_catchment=True),
        NeighborhoodNode("Bölücek", 1120, 6.289, "low", "Daire+Müstakil", "yeni_gelisen", "mid-upper_mid", "yeni_konut"),
        NeighborhoodNode("İnköy", 1554, 28.838, "kirsal", "Müstakil/Köy", "kirsal", "affordable", "koy"),
        NeighborhoodNode("Çalca", 199, 0.985, "", "Karma", "olgun", "affordable", "sanayi_cevresi", osb_proximity="core"),
        NeighborhoodNode("Evliya Çelebi", 9500, 1.0, "low", "Karma", "olgun", "mid", "saglik_havzasi", hospital_catchment=True, university_catchment=True),
        NeighborhoodNode("Saray", 0, 0.0, "middle", "Daire", "olgun", "mid", "merkezi", civic_catchment=True),
        NeighborhoodNode("Cumhuriyet", 0, 0.0, "middle", "Daire", "olgun", "mid", "merkezi"),
        NeighborhoodNode("Fatih", 0, 0.0, "middle", "Daire", "olgun", "mid", "merkezi"),
        NeighborhoodNode("Meydan", 0, 0.0, "middle", "Daire", "olgun", "mid", "merkezi"),
        NeighborhoodNode("Balıklı", 0, 0.0, "middle", "Daire", "olgun", "mid", "merkezi"),
        NeighborhoodNode("Servi", 0, 0.0, "middle", "Daire", "olgun", "mid", "merkezi"),
        NeighborhoodNode("75. Yıl", 0, 0.0, "high", "Daire", "olgun", "luxury", "merkezi"),
        NeighborhoodNode("Vefa", 0, 0.0, "mixed", "Daire", "donusum", "mid", "donusum"),
        NeighborhoodNode("Bahçelievler", 0, 0.0, "low", "Daire", "olgun", "affordable", "merkezi"),
        NeighborhoodNode("Hamidiye", 0, 0.0, "low", "Daire", "olgun", "affordable", "merkezi"),
        NeighborhoodNode("Maltepe", 0, 0.0, "low", "Daire", "olgun", "affordable", "merkezi"),
        NeighborhoodNode("Osmangazi", 0, 0.0, "low", "Daire", "donusum", "affordable", "donusum"),
        NeighborhoodNode("Sultanbağı", 0, 0.0, "low", "Daire", "donusum", "affordable-mid", "donusum"),
        NeighborhoodNode("İkizüyük", 0, 0.0, "low", "Daire", "donusum", "affordable", "donusum"),
        NeighborhoodNode("Okmeydanı", 0, 0.0, "middle", "Daire", "olgun", "mid", "merkezi"),
        NeighborhoodNode("Yenidoğan", 0, 0.0, "middle", "Daire", "olgun", "mid", "merkezi"),
        NeighborhoodNode("Hilalkent", 0, 0.0, "middle", "Daire", "yeni_gelisen", "mid", "yeni_konut"),
        NeighborhoodNode("Sporkent", 0, 0.0, "middle", "Daire", "yeni_gelisen", "mid", "yeni_konut"),
        NeighborhoodNode("Alayunt", 0, 0.0, "low", "Karma", "olgun", "affordable-mid", "sanayi_cevresi", osb_proximity="adjacent"),
        NeighborhoodNode("Bozcahöyük", 0, 0.0, "kirsal", "Müstakil", "kirsal", "affordable", "koy"),
        NeighborhoodNode("Enne", 0, 0.0, "kirsal", "Müstakil", "kirsal", "affordable", "koy"),
        NeighborhoodNode("Alipaşa", 0, 0.0, "high", "Daire", "olgun", "mid-luxury", "merkezi"),
        NeighborhoodNode("Gaybiefendi", 0, 0.0, "middle", "Daire", "olgun", "mid", "merkezi"),
        NeighborhoodNode("Yıldırım Beyazıt", 0, 0.0, "high", "Daire", "olgun", "mid-luxury", "merkezi"),
        NeighborhoodNode("100. Yıl", 0, 0.0, "low", "Daire", "olgun", "affordable", "merkezi"),
        NeighborhoodNode("Fuatpaşa", 0, 0.0, "middle", "Daire", "olgun", "mid", "merkezi"),
        NeighborhoodNode("Parmakören", 0, 0.0, "middle", "Daire", "yeni_gelisen", "mid", "yeni_konut"),
        NeighborhoodNode("Organize Sanayi", 0, 0.0, "low", "Ticari/Karma", "olgun", "affordable", "sanayi_cevresi", osb_proximity="core"),
    ]


_ADJACENT_PAIRS = [
    ("Dumlupınar", "Sporkent"),
    ("Dumlupınar", "Evliya Çelebi"),
    ("Dumlupınar", "Gaybiefendi"),
    ("Zafertepe", "Akkent"),
    ("Zafertepe", "Dumlupınar"),
    ("Zafertepe", "Evliya Çelebi"),
    ("Akkent", "Bölücek"),
    ("Akkent", "Osmangazi"),
    ("Alipaşa", "Saray"),
    ("Alipaşa", "Servi"),
    ("Alipaşa", "Meydan"),
    ("Alipaşa", "Yıldırım Beyazıt"),
    ("Alipaşa", "Balıklı"),
    ("Cumhuriyet", "Fatih"),
    ("Cumhuriyet", "Bahçelievler"),
    ("Bahçelievler", "100. Yıl"),
    ("Çalca", "Alayunt"),
    ("Çalca", "Organize Sanayi"),
    ("İnköy", "Bozcahöyük"),
    ("İnköy", "Enne"),
    ("Vefa", "Yıldırım Beyazıt"),
    ("Vefa", "Maltepe"),
    ("Hamidiye", "Maltepe"),
    ("Hilalkent", "Parmakören"),
]


class NeighborhoodGraph:
    """Kütahya Merkez mahalleleri için çok katmanlı talep yayılımı ve FSBO öncelik grafı."""

    def __init__(self) -> None:
        self.graph: nx.MultiDiGraph = nx.MultiDiGraph()
        self.nodes: Dict[str, NeighborhoodNode] = {}
        self._build_default_graph()

    def _add_bi_edge(self, u: str, v: str, edge_type: str, weight: float, reason: str = "") -> None:
        self.graph.add_edge(u, v, key=edge_type, edge_type=edge_type, weight=weight, reason=reason)
        self.graph.add_edge(v, u, key=edge_type, edge_type=edge_type, weight=weight, reason=reason)

    def _build_default_graph(self) -> None:
        for node in _seed_nodes():
            self.nodes[node.id] = node
            self.graph.add_node(node.id, profile=node)

        for u, v in _ADJACENT_PAIRS:
            if u in self.nodes and v in self.nodes:
                self._add_bi_edge(u, v, EDGE_ADJACENT, 0.35, "fiziksel_komsu")

        ids = list(self.nodes.keys())
        for i in range(len(ids)):
            a = self.nodes[ids[i]]
            for j in range(i + 1, len(ids)):
                b = self.nodes[ids[j]]
                if a.development and a.development == b.development:
                    w = 0.55 if a.development == "yeni_gelisen" else 0.35
                    self._add_bi_edge(a.id, b.id, EDGE_SAME_DEVELOPMENT_WAVE, w, a.development)
                if a.functional_zone and a.functional_zone == b.functional_zone:
                    w = 0.40 if a.functional_zone == "yeni_konut" else 0.25
                    self._add_bi_edge(a.id, b.id, EDGE_SIMILAR_PROFILE, w, a.functional_zone)
                if (
                    (a.hospital_catchment and b.hospital_catchment)
                    or (a.civic_catchment and b.civic_catchment)
                    or (a.university_catchment and b.university_catchment)
                    or (a.osb_proximity != "none" and b.osb_proximity != "none")
                ):
                    self._add_bi_edge(a.id, b.id, EDGE_SAME_CATCHMENT, 0.30, "kamu_etki_alani")

    def resolve_node_id(self, name: str) -> str:
        norm = normalize_neighborhood(name)
        if norm in self.nodes:
            return norm
        low = tr_norm(norm or name)
        for nid in self.nodes:
            if tr_norm(nid) == low or tr_norm(nid) in low:
                return nid
        return ""

    def spillover_score(self, source: str, target: str) -> float:
        src_id = self.resolve_node_id(source)
        tgt_id = self.resolve_node_id(target)
        if not src_id or not tgt_id or src_id == tgt_id:
            return 0.0
        src = self.nodes[src_id]
        tgt = self.nodes[tgt_id]

        # Birleşik kenar ağırlıkları (tekrar eden çoklu kenarların en güçlüsü baz alınır)
        best_by_type: Dict[str, float] = {}
        edge_bundle = self.graph.get_edge_data(src_id, tgt_id) or {}
        for _, attrs in edge_bundle.items():
            et = attrs.get("edge_type", "")
            w = float(attrs.get("weight", 0.0))
            if w > best_by_type.get(et, 0.0):
                best_by_type[et] = w

        raw_score = 0.0
        if best_by_type.get(EDGE_SAME_DEVELOPMENT_WAVE, 0.0) > 0:
            raw_score += 0.36 if src.development == "yeni_gelisen" else 0.24
        if best_by_type.get(EDGE_SIMILAR_PROFILE, 0.0) > 0:
            raw_score += 0.32 if src.functional_zone == "yeni_konut" else 0.20
        raw_score += 0.45 * best_by_type.get(EDGE_ADJACENT, 0.0)
        raw_score += 0.40 * best_by_type.get(EDGE_SAME_CATCHMENT, 0.0)

        # Fiyat bandı & konut tipi uyumu (Zafertepe -> Bölücek yüksek, TOKİ -> hafif düşük)
        if src.price_band == tgt.price_band:
            raw_score += 0.14
        elif {src.price_band, tgt.price_band} <= {"mid-luxury", "mid-upper_mid", "luxury"}:
            raw_score += 0.22
        elif "mid" in src.price_band and "mid" in tgt.price_band:
            raw_score += 0.08

        if tgt.housing_type == "Daire (TOKİ)" and src.housing_type != "Daire (TOKİ)":
            raw_score -= 0.18
        elif src.functional_zone == "yeni_konut" and tgt.functional_zone == "yeni_konut":
            raw_score += 0.08

        return round(min(1.0, max(0.0, raw_score)), 4)

    def demand_spillover(self, source: str, threshold: float = 0.65) -> List[Tuple[str, float]]:
        src_id = self.resolve_node_id(source)
        if not src_id:
            return []
        results: List[Tuple[str, float]] = []
        for tgt_id in self.nodes:
            if tgt_id == src_id:
                continue
            sc = self.spillover_score(src_id, tgt_id)
            if sc >= threshold:
                results.append((tgt_id, sc))
        results.sort(key=lambda x: x[1], reverse=True)
        return results

    def fsbo_opportunity(
        self,
        source: str,
        target: str,
        agent_coverage: float = 0.0,
    ) -> Dict[str, Any]:
        src_id = self.resolve_node_id(source)
        tgt_id = self.resolve_node_id(target)
        if not src_id or not tgt_id or src_id == tgt_id:
            return {"target": target, "score": 0.0, "spillover": 0.0, "density_factor": 0.0, "public_bonus": 0.0}

        tgt = self.nodes[tgt_id]
        spill = self.spillover_score(src_id, tgt_id)
        dens = tgt.density_factor
        cov = min(1.0, max(0.0, float(agent_coverage)))

        public_bonus = 0.0
        reasons: List[str] = []
        if tgt.hospital_catchment:
            public_bonus += 0.08
            reasons.append("hastane")
        if tgt.university_catchment:
            public_bonus += 0.07
            reasons.append("üniversite")
        if tgt.civic_catchment:
            public_bonus += 0.10
            reasons.append("adliye/kamu")
        if tgt.osb_proximity == "core":
            public_bonus += 0.05
            reasons.append("OSB")
        elif tgt.osb_proximity == "adjacent":
            public_bonus += 0.03
            reasons.append("OSB komşu")

        total = 0.50 * spill + 0.20 * dens + 0.15 * (1.0 - cov) + public_bonus
        return {
            "source": src_id,
            "target": tgt_id,
            "score": round(min(1.0, total), 4),
            "spillover": spill,
            "density_factor": dens,
            "public_bonus": round(public_bonus, 4),
            "reasons": reasons or ([tgt.development] if tgt.development else []),
        }

    def recommend_fsbo_targets(
        self,
        agent_regions: List[str],
        claimed_by_others: Optional[List[str]] = None,
        coverage_by_nb: Optional[Dict[str, float]] = None,
        limit: int = 8,
    ) -> List[Dict[str, Any]]:
        """Danışmanın kendi bölgeleri dışında kalan başkasının almadığı mahalleleri FSBO skoruna göre sıralar."""
        own_ids = {self.resolve_node_id(r) for r in agent_regions if self.resolve_node_id(r)}
        claimed_ids = {self.resolve_node_id(r) for r in (claimed_by_others or []) if self.resolve_node_id(r)}
        if not own_ids:
            return []

        cov_map = {self.resolve_node_id(k) or k: v for k, v in (coverage_by_nb or {}).items()}
        best_by_target: Dict[str, Dict[str, Any]] = {}
        for tgt_id in self.nodes:
            if tgt_id in own_ids or tgt_id in claimed_ids:
                continue
            cov = float(cov_map.get(tgt_id, 0.0))
            for src_id in own_ids:
                opp = self.fsbo_opportunity(src_id, tgt_id, agent_coverage=cov)
                prev = best_by_target.get(tgt_id)
                if not prev or opp["score"] > prev["score"]:
                    best_by_target[tgt_id] = opp

        ranked = sorted(best_by_target.values(), key=lambda x: x["score"], reverse=True)
        return ranked[:limit]


default_graph = NeighborhoodGraph()


def fsbo_opportunity(source: str, target: str, graph: Optional[NeighborhoodGraph] = None, agent_coverage: float = 0.0) -> Dict[str, Any]:
    g = graph or default_graph
    return g.fsbo_opportunity(source, target, agent_coverage=agent_coverage)
