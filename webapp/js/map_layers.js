function renderMapLayers(points) {
  pinsLayer.clearLayers();
  if (heatLayer) {
    map.removeLayer(heatLayer);
    heatLayer = null;
  }
  cellLayer.clearLayers();
  renderHeatLayer(points || [], (lastResult && lastResult.nb_cells) || []);
  if (!points || !points.length) return;

  if (showPins) {
    points.forEach((pt) => {
      const color = pt.band === "deal" ? "#22c55e" : (pt.band === "high" ? "#f87171" : "#e5c67e");
      const m = L.circleMarker([pt.lat, pt.lng], {
        radius: pt.in_scope ? 8 : 5.5,
        fillColor: color,
        color: pt.in_scope ? "#ffffff" : "#0e1116",
        weight: pt.in_scope ? 2 : 1,
        fillOpacity: pt.in_scope ? 0.95 : 0.6,
      }).addTo(pinsLayer);
      const sign = pt.delta_pct > 0 ? `+${pt.delta_pct}%` : `${pt.delta_pct}%`;
      const srcName = pt.source === "portfolio" ? "İmza Portföy" : (pt.source === "bank" ? "Bankadan" : (pt.source === "builder" ? "İnşaat Firması" : (pt.source === "agency" ? "Emlak Ofisi" : "Sahibinden")));
      const linkHtml = (!presentMode && pt.url)
        ? `<br/><a href="${esc(pt.url)}" target="_blank" rel="noopener" style="color:#2563eb;font-weight:700;">🔗 İlanı Aç</a>`
        : "";
      const srcLine = presentMode ? "" : `<br/><span style="color:#64748b;">Kaynak: ${srcName}</span>`;
      const distLine = pt.distance_m != null ? ` • ${pt.distance_m} m` : "";
      const isLandPt = Boolean(lastResult && lastResult.is_land);
      const landTags = [];
      if (pt.zoning_status) landTags.push(pt.zoning_status);
      else if (pt.land_zoning) landTags.push(pt.land_zoning);
      if (pt.kaks_emsal) landTags.push(`Emsal ${pt.kaks_emsal}`);
      if (pt.deed_status) landTags.push(pt.deed_status);
      else if (pt.land_deed) landTags.push(pt.land_deed);
      if (pt.ada_no || pt.parsel_no) landTags.push(`Ada/P: ${pt.ada_no || "-"}/${pt.parsel_no || "-"}`);
      const landPopup = isLandPt
        ? ` • ${Number(pt.price_per_sqm * 1000).toLocaleString("tr-TR")} TL/dönüm${landTags.length ? ` • ${esc(landTags.join(" / "))}` : ""}`
        : (pt.amort_years > 0 ? ` • ⏱ ${pt.amort_years} yıl` : "");
      const pcLine = (pt.price_change && pt.price_change.prev_price)
        ? `<br/><span style="color:${pt.price_change.delta_pct < 0 ? "#16a34a" : "#dc2626"};font-weight:700;">${pt.price_change.delta_pct < 0 ? "📉" : "📈"} ${fmtTL(pt.price_change.prev_price)} → ${fmtTL(pt.price_change.current_price)} (${pt.price_change.delta_pct > 0 ? "+" : ""}${pt.price_change.delta_pct}%)</span>`
        : "";
      const sqmTag = fmtSqmBadge(pt, isLandPt);
      m.bindPopup(
        `<b>${esc(presentMode ? (pt.neighborhood + " Emsal") : pt.title)}</b><br/>` +
        `${esc(pt.neighborhood)} • ${sqmTag}${distLine}${pt.price_date ? " • 🗓 " + esc(pt.price_date) : ""}<br/>` +
        `<b>${fmtTL(pt.price)}</b> (${Number(pt.price_per_sqm).toLocaleString("tr-TR")} TL/m², ${sign})${landPopup}` +
        pcLine + srcLine + linkHtml
      );
    });
  }

}

const LAYER_DEFS = {
  price: { title: "💰 m² Fiyat", lo: "Ucuz", hi: "Pahalı", stops: [[0, "#22c55e"], [0.5, "#eab308"], [1, "#ef4444"]], grad: { 0.25: "#22c55e", 0.55: "#eab308", 0.85: "#f97316", 1.0: "#ef4444" } },
  amort: { title: "⏱ Amortisman Süresi", lo: "Hızlı (az yıl)", hi: "Yavaş (çok yıl)", stops: [[0, "#22c55e"], [0.5, "#eab308"], [1, "#ef4444"]], grad: { 0.25: "#22c55e", 0.55: "#eab308", 0.85: "#f97316", 1.0: "#ef4444" } },
  opp: { title: "📉 Fırsat / İndirim", lo: "Az", hi: "Çok fırsat", stops: [[0, "#1e3a8a"], [0.5, "#22c55e"], [1, "#fde047"]], grad: { 0.2: "#1e3a8a", 0.55: "#22c55e", 1.0: "#fde047" } },
  supply: { title: "📊 Arz Yoğunluğu", lo: "Az ilan", hi: "Yoğun", stops: [[0, "#312e81"], [0.5, "#ec4899"], [1, "#fde047"]], grad: { 0.25: "#312e81", 0.6: "#ec4899", 1.0: "#fde047" } },
  fsbo: { title: "👤 FSBO Avı (Sahibinden)", lo: "Az", hi: "Çok", stops: [[0, "#164e63"], [0.5, "#06b6d4"], [1, "#a7f3d0"]], grad: { 0.25: "#164e63", 0.6: "#06b6d4", 1.0: "#a7f3d0" } },
};

function hexToRgb(h) {
  const n = parseInt(h.replace("#", ""), 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}
function rampColor(stops, t) {
  const tt = Math.max(0, Math.min(1, t));
  for (let i = 0; i < stops.length - 1; i++) {
    const [a, ca] = stops[i];
    const [b, cb] = stops[i + 1];
    if (tt >= a && tt <= b) {
      const k = b > a ? (tt - a) / (b - a) : 0;
      const A = hexToRgb(ca);
      const B = hexToRgb(cb);
      return `rgb(${Math.round(A[0] + (B[0] - A[0]) * k)},${Math.round(A[1] + (B[1] - A[1]) * k)},${Math.round(A[2] + (B[2] - A[2]) * k)})`;
    }
  }
  return stops[stops.length - 1][1];
}

function pointWeight(mode, p) {
  if (mode === "price") return p.price_per_sqm > 0 ? p.price_per_sqm : null;
  if (mode === "amort") return p.amort_years > 0 ? p.amort_years : null;
  if (mode === "opp") {
    const dealPart = p.delta_pct <= -12 ? 1 : Math.max(0, -p.delta_pct / 12);
    const dropPart = p.drop_pct < 0 ? Math.min(1, Math.abs(p.drop_pct) / 12) : 0;
    const s = dealPart * 0.7 + dropPart * 0.6;
    return s > 0.05 ? s : null;
  }
  if (mode === "supply") return 1;
  if (mode === "fsbo") return p.source === "fsbo" ? 1 : null;
  return null;
}

function cellValue(mode, c) {
  if (mode === "price") return c.median_m2 > 0 ? c.median_m2 : null;
  if (mode === "amort") return c.amort_years > 0 ? c.amort_years : null;
  if (mode === "opp") { const v = (c.deal_count || 0) + (c.drop_count || 0); return v > 0 ? v : null; }
  if (mode === "supply") return c.count > 0 ? c.count : null;
  if (mode === "fsbo") return c.fsbo_count > 0 ? c.fsbo_count : null;
  return null;
}

function renderHeatLayer(points, cells) {
  const legend = document.getElementById("layer-legend");
  if (!showHeat) {
    legend.classList.add("hidden");
    return;
  }
  const mode = currentLayerMode;
  const def = LAYER_DEFS[mode] || LAYER_DEFS.price;
  legend.classList.remove("hidden");
  document.getElementById("layer-legend-title").textContent = def.title;
  document.getElementById("layer-lo").textContent = def.lo;
  document.getElementById("layer-hi").textContent = def.hi;
  document.getElementById("layer-legend-bar").style.background =
    `linear-gradient(90deg, ${def.stops.map(([a, c]) => `${c} ${Math.round(a * 100)}%`).join(", ")})`;
  const noteEl = document.getElementById("layer-note");

  const gpsPts = (points || []).map((p) => ({ p, w: pointWeight(mode, p) })).filter((x) => x.w != null);
  if (gpsPts.length >= 15 && typeof L.heatLayer === "function") {
    const maxW = Math.max(...gpsPts.map((x) => x.w), 1e-9);
    const density = mode === "supply" || mode === "fsbo" || mode === "opp";
    const data = gpsPts.map((x) => [x.p.lat, x.p.lng, density ? Math.min(1, 0.4 + 0.6 * (x.w / maxW)) : Math.max(0.25, x.w / maxW)]);
    heatLayer = L.heatLayer(data, { radius: 28, blur: 20, maxZoom: 16, gradient: def.grad }).addTo(map);
    noteEl.textContent = `GPS'li ${gpsPts.length} ilan ısı katmanı`;
    return;
  }

  const vals = (cells || []).map((c) => ({ c, v: cellValue(mode, c) })).filter((x) => x.v != null && x.v > 0);
  if (!vals.length) {
    noteEl.textContent = "Bu katman için yeterli veri yok.";
    return;
  }
  const minV = Math.min(...vals.map((x) => x.v));
  const maxV = Math.max(...vals.map((x) => x.v));
  vals.forEach(({ c, v }) => {
    const t = maxV > minV ? (v - minV) / (maxV - minV) : 0.6;
    const color = rampColor(def.stops, t);
    const circ = L.circle([c.lat, c.lng], {
      radius: 260 + Math.min(260, c.count * 18),
      color,
      weight: 1.5,
      fillColor: color,
      fillOpacity: 0.45,
    }).addTo(cellLayer);
    circ.bindTooltip(
      `<b>${esc(c.neighborhood)}</b> (${c.count} ilan)<br/>${Number(c.median_m2).toLocaleString("tr-TR")} TL/m² (${c.vs_city_pct > 0 ? "+" : ""}${c.vs_city_pct}%)` +
      `${c.amort_years > 0 ? `<br/>⏱ ${c.amort_years} yıl` : ""}` +
      `<br/>🔥 Fırsat: ${c.deal_count} • 📉 İndirim: ${c.drop_count}${c.avg_drop_pct ? ` (%${c.avg_drop_pct})` : ""}` +
      `<br/>👤 FSBO: ${c.fsbo_count}`,
      { sticky: true }
    );
  });
  noteEl.textContent = "Mahalle düzeyi (GPS'li ilan az; detay çektikçe sokak ısısına geçer)";
}
