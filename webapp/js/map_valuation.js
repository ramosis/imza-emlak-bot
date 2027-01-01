function renderResult(data) {
  lastResult = data;
  // Yürüyüş alanı geldiyse altta çok silik bir bölge gölgesi + sadece sokaklardan yavaş yayılma animasyonu çiz
  clearWalkVisuals();
  const hasWalkSegs = Boolean(data && Array.isArray(data.walk_segments) && data.walk_segments.length);
  if (data && data.isochrone_geojson) {
    if (radiusCircle) {
      map.removeLayer(radiusCircle);
      radiusCircle = null;
    }
    isochroneLayer = L.geoJSON(data.isochrone_geojson, {
      pane: "walkShadowPane",
      style: hasWalkSegs ? {
        color: "#0284c7",
        weight: 1.5,
        opacity: 0.45,
        dashArray: "5 5",
        fillColor: "#0ea5e9",
        fillOpacity: 0.10,
        interactive: false,
      } : {
        color: "#0284c7",
        weight: 2.5,
        fillColor: "#38bdf8",
        fillOpacity: 0.15,
        interactive: false,
      },
    }).addTo(map);
  }
  if (hasWalkSegs) {
    const radM = Number(data.walk_radius_m || document.getElementById("f-radius").value || 500);
    animateWalkStreets(data.walk_segments, radM);
  } else if (selectedLat && selectedLng && !radiusCircle && !(data && data.isochrone_geojson)) {
    const rad = parseInt(document.getElementById("f-radius").value || "500", 10);
    radiusCircle = L.circle([selectedLat, selectedLng], {
      radius: rad,
      color: "#c9a45c",
      weight: 2,
      dashArray: "6 6",
      fillColor: "#c9a45c",
      fillOpacity: 0.10,
    }).addTo(map);
  }
  const box = document.getElementById("result-box");
  if (!data || !data.has_estimate) {
    const noteTxt = data && data.scope_note ? `<div class="muted" style="color:#fde047;margin-bottom:4px;">ℹ️ ${esc(data.scope_note)}</div>` : "";
    box.innerHTML = `${noteTxt}<div class="muted">Bu filtreler için yeterli emsal bulunamadı. Dönemi <b>Tümü</b> yapabilir veya "Sadece seçili yarıçap" kutusunu kaldırabilirsiniz.</div>`;
    document.getElementById("comp-count").textContent = "0";
    document.getElementById("comps-list").innerHTML = `<div class="muted">Emsal yok.</div>`;
    renderMapLayers(data && data.all_map_points ? data.all_map_points : []);
    return;
  }

  if (!nbPopulated && Array.isArray(data.neighborhoods) && data.neighborhoods.length) {
    const sel = document.getElementById("f-nb");
    const cur = sel.value;
    sel.innerHTML = `<option value="">Harita Noktasına Göre</option>` +
      data.neighborhoods.map((n) => `<option value="${esc(n)}">${esc(n)}</option>`).join("");
    sel.value = cur;
    nbPopulated = true;
  }

  const est = data.estimate || {};
  const confMap = {
    high: { cls: "high", txt: "🟢 Yüksek Güven" },
    medium: { cls: "medium", txt: "🟡 Orta Güven" },
    low: { cls: "low", txt: "🔴 Düşük Güven (Az Emsal)" },
  };
  const conf = confMap[data.confidence] || confMap.low;
  const sc = data.source_counts || {};
  const adjHtml = (data.adjustments || []).map((a) => {
    const sgn = a.pct > 0 ? `+${a.pct}%` : `${a.pct}%`;
    return `<span class="pill gold">${esc(a.label)}: ${sgn}</span>`;
  }).join("");
  const rentHtml = est.est_rent > 0
    ? `<div class="pill-row">
         <span class="pill">🔑 Tahmini Kira: <b>${fmtTL(est.est_rent)}/ay</b></span>
         ${est.amort_years > 0 ? `<span class="pill">⏱ Amortisman: <b>${est.amort_years} yıl</b></span>` : ""}
       </div>`
    : "";
  const dropSummaryHtml = est.price_drop_count > 0
    ? `<div class="pill-row"><span class="pill high">📉 Bölgede fiyatı düşen ${est.price_drop_count} emsal • ort. ${est.avg_drop_pct}%</span></div>`
    : "";
  const inflSummaryHtml = (Number(data.inflation_monthly_pct || 0) > 0 && Number(data.inflation_adjusted_count || 0) > 0)
    ? `<div class="pill-row"><span class="pill gold">📈 Enflasyon Muhasebesi (%${data.inflation_monthly_pct}/ay • ${data.inflation_adjusted_count} eski emsal güncellendi)</span></div>`
    : "";
  const srcBits = [
    `👤${sc.fsbo || 0}`,
    `🏢${sc.agency || 0}`,
    sc.builder ? `🏗${sc.builder}` : "",
    sc.bank ? `🏦${sc.bank}` : "",
    `🏠${sc.portfolio || 0}`,
  ].filter(Boolean).join(" • ");
  const srcPill = presentMode ? "" : `<span class="pill">${srcBits}</span>`;

  const isLandRes = Boolean(data.is_land);
  const nearbyPois = Array.isArray(data.nearby_pois) ? data.nearby_pois : [];
  const nearbyPoisHtml = nearbyPois.length
    ? `<div style="margin-top:4px;border-top:1px solid #263144;padding-top:6px;">
         <div class="muted" style="font-size:10px;font-weight:700;color:#93c5fd;margin-bottom:4px;">🏛 ÇEVRE ODAKLARI (EN YAKINLAR)</div>
         <div class="pill-row">
           ${nearbyPois.map((p) => `<span class="pill" style="cursor:pointer;" onclick="focusComparable(${p.lat}, ${p.lng}, '')" title="${esc(p.label)}: ${esc(p.name)}">${esc(p.icon)} ${esc(p.name.length > 22 ? p.name.slice(0, 21) + "…" : p.name)} · <b>${p.distance_m}m</b>${p.distance_is_walk ? " 🚶" : ""}</span>`).join("")}
         </div>
       </div>`
    : "";
  const sqmSum = data.sqm_summary || {};
  const sqmModeTag = isLandRes ? "" : (data.sqm_mode === "gross" ? " Brüt" : (data.sqm_mode === "net" ? " Net" : ""));
  const sqmNoteBits = [];
  if (!isLandRes && Number(sqmSum.est_count || 0) > 0) {
    sqmNoteBits.push(
      data.sqm_mode === "gross"
        ? `${sqmSum.est_count} emsal Net→Brüt (÷0,875) çevrildi`
        : `${sqmSum.est_count} emsal Brüt→Net (×0,875) çevrildi`
    );
  }
  if (!isLandRes && Number(sqmSum.fallback_count || 0) > 0) {
    sqmNoteBits.push(`${sqmSum.fallback_count} emsalde yalnızca ${data.sqm_mode === "net" ? "Brüt" : "Net"} kayıtlı`);
  }
  const sqmMixHtml = sqmNoteBits.length
    ? `<div class="pill-row"><span class="pill gold">📐 ${esc(sqmNoteBits.join(" • "))}</span></div>`
    : "";
  box.innerHTML = `
    <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;flex-wrap:wrap;">
      <div class="sec-title">TAHMİNİ DEĞER (${est.sqm} m²${sqmModeTag})</div>
      <span class="pill ${conf.cls}">${conf.txt} (n=${data.sample_count})</span>
    </div>
    <div class="band-grid">
      <div class="band-box">
        <div class="band-lbl">🟢 Hızlı Satış</div>
        <div class="band-val">${fmtTL(est.quick_sale_price)}</div>
        <div class="band-m2">${fmtM2Line(est.m2_low, est.donum_low, isLandRes)}</div>
      </div>
      <div class="band-box mid">
        <div class="band-lbl">🏆 Adil Piyasa</div>
        <div class="band-val">${fmtTL(est.fair_price)}</div>
        <div class="band-m2">${fmtM2Line(est.m2_median, est.donum_median, isLandRes)}</div>
      </div>
      <div class="band-box">
        <div class="band-lbl">🟠 Liste Üst Bant</div>
        <div class="band-val">${fmtTL(est.list_price)}</div>
        <div class="band-m2">${fmtM2Line(est.m2_high, est.donum_high, isLandRes)}</div>
      </div>
    </div>
    <div class="pill-row">
      <span class="pill">📍 Kapsam: <b>${esc(data.scope_label)}</b></span>
      ${srcPill}
      ${adjHtml}
    </div>
    ${sqmMixHtml}
    ${data.scope_note ? `<div class="muted" style="font-size:11px;color:#fde047;">ℹ️ ${esc(data.scope_note)}</div>` : ""}
    ${dropSummaryHtml}
    ${inflSummaryHtml}
    ${rentHtml}
    ${nearbyPoisHtml}
  `;

  const comps = data.comparables || [];
  document.getElementById("comp-count").textContent = String(comps.length);
  document.getElementById("comp-sub").textContent = data.inferred_neighborhood ? `Bölge: ${data.inferred_neighborhood}` : "";
  const listEl = document.getElementById("comps-list");
  listEl.innerHTML = comps.map((c) => {
    const srcCls = c.source === "portfolio" ? "src-portfolio" : (c.source === "bank" ? "src-bank" : (c.source === "builder" ? "src-builder" : (c.source === "agency" ? "src-agency" : "src-fsbo")));
    const srcLbl = c.source === "portfolio" ? "Portföy" : (c.source === "bank" ? "Bankadan" : (c.source === "builder" ? "İnşaat" : (c.source === "agency" ? "Ofis" : "FSBO")));
    const distTxt = c.distance_m != null ? `${c.distance_is_walk ? "🚶" : "📏"} ${c.distance_m} m` : "";
    const ageTxt = !isLandRes && c.age_bucket ? `🏗 ${c.age_bucket} yaş` : "";
    const siteTxt = !isLandRes && c.in_site ? "🏢 Site" : "";
    const zoningMap = { imarli: "İmarlı", ticari: "Ticari İmarlı", sanayi: "Sanayi İmarlı", imarsiz: "İmarsız / Tarla" };
    const deedMap = { mustakil: "Müstakil Tapu", hisseli: "Hisseli Tapu" };
    const zTxt = c.zoning_status ? `📐 ${esc(c.zoning_status)}` : (c.land_zoning ? `📐 ${zoningMap[c.land_zoning] || c.land_zoning}` : "");
    const kTxt = c.kaks_emsal ? `Emsal: ${esc(c.kaks_emsal)}` : "";
    const gTxt = c.gabari ? `Gabari: ${esc(c.gabari)}` : "";
    const dTxt = c.deed_status ? `📜 ${esc(c.deed_status)}` : (c.land_deed ? `📜 ${deedMap[c.land_deed] || c.land_deed}` : "");
    const apTxt = (c.ada_no || c.parsel_no) ? `🗺 ${esc(c.ada_no || "-")}/${esc(c.parsel_no || "-")}` : "";
    const m2Disp = isLandRes
      ? `${Number(c.price_per_sqm).toLocaleString("tr-TR")} TL/m² (${Number(c.price_per_sqm * 1000).toLocaleString("tr-TR")} TL/dönüm)`
      : `${Number(c.price_per_sqm).toLocaleString("tr-TR")} TL/m²`;
    const dateTxt = c.price_date ? `🗓 ${c.price_date}` : "";
    const pcBadge = (c.price_change && c.price_change.prev_price)
      ? `<div style="font-size:11px;font-weight:700;color:${c.price_change.delta_pct < 0 ? "#86efac" : "#fca5a5"};">${c.price_change.delta_pct < 0 ? "📉" : "📈"} ${fmtTL(c.price_change.prev_price)} → ${fmtTL(c.price_change.current_price)} (${c.price_change.delta_pct > 0 ? "+" : ""}${c.price_change.delta_pct}%)</div>`
      : "";
    const inflBadge = (Number(c.inflation_adj_pct || 0) > 0 && c.raw_price)
      ? `<div style="font-size:11px;font-weight:600;color:#fde68a;">📈 Enflasyon Düzeltmesi (${c.age_days}g): ${fmtTL(c.raw_price)} → <b>${fmtTL(c.price)}</b> (+%${c.inflation_adj_pct})</div>`
      : "";
    const titleDisp = presentMode ? `${c.neighborhood || "Kütahya"} • ${c.property_type} ${c.rooms || ""}` : c.title;
    return `
      <div class="comp-item" onclick="focusComparable(${Number(c.lat || 0)}, ${Number(c.lng || 0)}, '${esc(presentMode ? "" : (c.url || ""))}')">
        <div class="comp-top">
          <span class="comp-price">${fmtTL(c.price)}</span>
          <span class="comp-m2">${m2Disp}</span>
        </div>
        ${pcBadge}
        ${inflBadge}
        <div class="comp-title">${esc(titleDisp)}</div>
        <div class="comp-meta">
          <span>${esc(c.neighborhood || "-")} • ${fmtSqmBadge(c, isLandRes)} ${!isLandRes && c.rooms ? "• " + esc(c.rooms) : ""} ${distTxt}</span>
          ${presentMode ? "" : `<span class="src-tag ${srcCls}">${srcLbl}</span>`}
        </div>
        <div class="comp-meta">
          <span>${[zTxt, kTxt, gTxt, dTxt, apTxt, ageTxt, siteTxt, c.builder_name ? "🏢 " + esc(c.builder_name) : ""].filter(Boolean).join(" • ")}</span>
          <span>${dateTxt}</span>
        </div>
      </div>`;
  }).join("") || `<div class="muted">Emsal bulunamadı.</div>`;

  renderMapLayers(data.all_map_points || []);
}

function focusComparable(lat, lng, url) {
  if (lat && lng) {
    map.setView([lat, lng], 16, { animate: true });
  } else if (url) {
    window.open(url, "_blank", "noopener");
  }
}

function isLandMode() {
  const cat = document.getElementById("f-cat").value;
  const pt = document.getElementById("f-pt").value;
  return cat === "arsa" || ["Arsa", "Tarla", "Bağ & Bahçe", "Zeytinlik"].includes(pt);
}

function updateFieldModes() {
  const isLand = isLandMode();
  document.getElementById("land-filters").classList.toggle("hidden", !isLand);
  document.querySelectorAll(".res-only").forEach((el) => el.classList.toggle("hidden", isLand));
  const sqmMode = document.getElementById("f-sqm-mode") ? document.getElementById("f-sqm-mode").value : "net";
  document.getElementById("sqm-lbl").textContent = isLand
    ? "Arsa / Tarla m²"
    : (sqmMode === "gross" ? "Brüt m²" : "Net m²");
  const dm = document.getElementById("f-dist-mode");
  if (isLand) {
    dm.value = "straight";
  } else if (dm.value === "straight") {
    dm.value = "local_walking";
  }
}

let valAbortCtrl = null;
async function runValuation() {
  if (!apiKey) {
    document.getElementById("auth-overlay").classList.remove("hidden");
    return;
  }
  if (valAbortCtrl) {
    try { valAbortCtrl.abort(); } catch {}
  }
  valAbortCtrl = new AbortController();
  const inflVal = document.getElementById("f-infl").value;
  const inflMode = inflVal === "auto" ? "auto" : (inflVal === "off" ? "off" : "fixed");
  const inflPct = inflMode === "fixed" ? inflVal : "0";
  const isLand = isLandMode();
  const qs = new URLSearchParams({
    lat: String(selectedLat || 0),
    lng: String(selectedLng || 0),
    radius_m: document.getElementById("f-radius").value,
    neighborhood: document.getElementById("f-nb").value,
    listing_type: document.getElementById("f-lt").value,
    property_category: document.getElementById("f-cat").value,
    property_type: document.getElementById("f-pt").value,
    sqm: document.getElementById("f-sqm").value || "100",
    rooms: isLand ? "" : document.getElementById("f-rooms").value,
    age_bucket: isLand ? "" : document.getElementById("f-age").value,
    in_site: isLand ? "" : document.getElementById("f-site").value,
    area_band: isLand ? document.getElementById("f-area").value : "",
    land_zoning: isLand ? document.getElementById("f-zoning").value : "",
    land_deed: isLand ? document.getElementById("f-deed").value : "",
    sqm_mode: isLand ? "auto" : document.getElementById("f-sqm-mode").value,
    days: document.getElementById("f-days").value,
    source: document.getElementById("f-source").value,
    strict_radius: document.getElementById("f-strict").checked ? "1" : "0",
    distance_mode: document.getElementById("f-dist-mode").value,
    inflation_mode: inflMode,
    inflation_monthly_pct: inflPct,
  });
  document.getElementById("result-box").innerHTML = `<div class="muted">⏳ Emsaller taranıyor...</div>`;
  try {
    const resp = await fetch(`/api/valuate?${qs.toString()}`, {
      headers: { "X-Api-Key": apiKey },
      signal: valAbortCtrl.signal,
    });
    if (resp.status === 401 || resp.status === 403) {
      document.getElementById("auth-overlay").classList.remove("hidden");
      document.getElementById("auth-err").textContent = "Erişim anahtarı geçersiz. Lütfen kontrol edin.";
      return;
    }
    const data = await resp.json();
    document.getElementById("auth-overlay").classList.add("hidden");
    renderResult(data);
  } catch (err) {
    if (err && err.name === "AbortError") return;
    document.getElementById("result-box").innerHTML = `<div class="muted" style="color:#fca5a5;">❌ Bağlantı hatası: ${esc(err.message)}</div>`;
  }
}

document.getElementById("btn-auth-save").addEventListener("click", () => {
  const val = document.getElementById("auth-key-input").value.trim();
  if (!val) return;
  apiKey = val;
  localStorage.setItem("imza_map_key", apiKey);
  document.getElementById("auth-err").textContent = "";
  runValuation();
});

document.getElementById("btn-run").addEventListener("click", runValuation);
document.getElementById("btn-clear-pin").addEventListener("click", () => {
  selectedLat = 0;
  selectedLng = 0;
  if (targetMarker) { map.removeLayer(targetMarker); targetMarker = null; }
  if (radiusCircle) { map.removeLayer(radiusCircle); radiusCircle = null; }
  clearWalkVisuals();
  document.getElementById("f-nb").value = "";
  document.getElementById("map-hint").textContent = "👆 Değerlemek istediğiniz konuma haritada tıklayın";
  runValuation();
});

const CAT_SUBTYPES = {
  konut: [
    ["tumu", "Tüm Konutlar"],
    ["Daire", "Daire"],
    ["Rezidans", "Rezidans"],
    ["Villa", "Villa"],
    ["Müstakil Ev", "Müstakil Ev"],
    ["Yazlık", "Yazlık"],
    ["Bungalov", "Bungalov"],
    ["Prefabrik Ev", "Prefabrik Ev"],
    ["Çiftlik Evi", "Çiftlik Evi"],
    ["Köşk & Konak", "Köşk & Konak"],
    ["Kooperatif", "Kooperatif"],
  ],
  is_yeri: [
    ["tumu", "Tüm İş Yerleri"],
    ["Dükkan & Mağaza", "Dükkan & Mağaza"],
    ["İş Yeri", "Ofis / Büro / İş Yeri"],
    ["Fabrika & Atölye", "Fabrika & Atölye"],
    ["Depo", "Depo / Antrepo"],
  ],
  arsa: [
    ["tumu", "Tüm Arsa & Tarlalar"],
    ["Arsa", "Arsa"],
    ["Tarla", "Tarla"],
    ["Bağ & Bahçe", "Bağ & Bahçe"],
    ["Zeytinlik", "Zeytinlik"],
  ],
  bina: [["Bina", "Bina (Komple)"]],
  turistik_tesis: [["Turistik Tesis", "Turistik Tesis"]],
  devre_mulk: [["Devre Mülk", "Devre Mülk"]],
  all: [
    ["tumu", "Tümü"],
    ["Daire", "Daire"],
    ["Villa", "Villa"],
    ["Müstakil Ev", "Müstakil Ev"],
    ["Dükkan & Mağaza", "Dükkan & Mağaza"],
    ["İş Yeri", "İş Yeri"],
    ["Arsa", "Arsa"],
    ["Tarla", "Tarla"],
    ["Bina", "Bina (Komple)"],
  ],
};

function syncSubtypesForCategory(preferVal = "") {
  const cat = document.getElementById("f-cat").value;
  const ptSel = document.getElementById("f-pt");
  const opts = CAT_SUBTYPES[cat] || CAT_SUBTYPES.all;
  ptSel.innerHTML = opts.map(([v, lbl]) => `<option value="${esc(v)}">${esc(lbl)}</option>`).join("");
  if (preferVal && opts.some(([v]) => v === preferVal)) ptSel.value = preferVal;
  else ptSel.value = opts[0][0];
  updateFieldModes();
}

syncSubtypesForCategory("Daire");

document.getElementById("f-cat").addEventListener("change", () => {
  syncSubtypesForCategory();
  if (selectedLat && selectedLng) setTargetPoint(selectedLat, selectedLng, true);
  else runValuation();
});
document.getElementById("f-pt").addEventListener("change", () => {
  updateFieldModes();
  if (selectedLat && selectedLng) setTargetPoint(selectedLat, selectedLng, true);
  else runValuation();
});
document.getElementById("f-radius").addEventListener("change", () => {
  if (selectedLat && selectedLng) setTargetPoint(selectedLat, selectedLng, true);
  else runValuation();
});
document.getElementById("f-dist-mode").addEventListener("change", () => {
  if (selectedLat && selectedLng) setTargetPoint(selectedLat, selectedLng, true);
  else runValuation();
});
["f-lt", "f-rooms", "f-age", "f-site", "f-area", "f-zoning", "f-deed", "f-days", "f-nb", "f-source", "f-strict", "f-infl"].forEach((id) => {
  document.getElementById(id).addEventListener("change", runValuation);
});
document.getElementById("f-sqm-mode").addEventListener("change", () => {
  updateFieldModes();
  runValuation();
});
document.getElementById("f-sqm").addEventListener("input", () => {
  clearTimeout(window._sqt);
  window._sqt = setTimeout(runValuation, 350);
});

document.getElementById("btn-gps").addEventListener("click", () => {
  if (!navigator.geolocation) return showToast("⚠️ Tarayıcı konum desteklemiyor.");
  navigator.geolocation.getCurrentPosition(
    (pos) => {
      map.setView([pos.coords.latitude, pos.coords.longitude], 15);
      setTargetPoint(pos.coords.latitude, pos.coords.longitude, true);
    },
    () => showToast("⚠️ Konum izni alınamadı.")
  );
});

document.getElementById("f-layer").addEventListener("change", (e) => {
  currentLayerMode = e.target.value || "price";
  if (!showHeat) {
    showHeat = true;
    document.getElementById("btn-heat").classList.add("active");
  }
  if (lastResult) renderMapLayers(lastResult.all_map_points || []);
  else runValuation();
});

document.getElementById("btn-heat").addEventListener("click", (e) => {
  showHeat = !showHeat;
  e.target.classList.toggle("active", showHeat);
  if (lastResult) renderMapLayers(lastResult.all_map_points || []);
});

document.getElementById("btn-sat").addEventListener("click", (e) => {
  satOn = !satOn;
  e.target.classList.toggle("active", satOn);
  if (satOn) {
    if (map.hasLayer(osmLayer)) map.removeLayer(osmLayer);
    satLayer.addTo(map);
    satLabels.addTo(map);
  } else {
    if (map.hasLayer(satLayer)) map.removeLayer(satLayer);
    if (map.hasLayer(satLabels)) map.removeLayer(satLabels);
    osmLayer.addTo(map);
  }
});

document.getElementById("btn-tkgm").addEventListener("click", async () => {
  if (selectedLat && selectedLng) {
    const coord = `${selectedLat.toFixed(6)}, ${selectedLng.toFixed(6)}`;
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(coord);
      }
      showToast(`📋 Koordinat (${coord}) kopyalandı — TKGM Parsel Sorgu açılıyor`);
    } catch {
      showToast(`🏛 Koordinat: ${coord} — TKGM açılıyor`);
    }
  } else {
    showToast("🏛 TKGM Parsel Sorgu açılıyor...");
  }
  window.open("https://parselsorgu.tkgm.gov.tr/", "_blank", "noopener");
});

document.getElementById("btn-pins").addEventListener("click", (e) => {
  showPins = !showPins;
  e.target.classList.toggle("active", showPins);
  if (lastResult) renderMapLayers(lastResult.all_map_points || []);
});

document.getElementById("btn-present").addEventListener("click", (e) => {
  presentMode = !presentMode;
  e.target.classList.toggle("present-on", presentMode);
  e.target.textContent = presentMode ? "🔓 Danışman Modu" : "✨ Sunum Modu";
  document.getElementById("brand-title").textContent = presentMode
    ? "🏛 İMZA GYO • MÜŞTERİ EKSPERTİZ SUNUMU"
    : "🏛 İMZA GYO • HIZLI DEĞERLEME HARİTASI";
  document.getElementById("src-wrap").classList.toggle("hidden", presentMode);
  if (lastResult) renderResult(lastResult);
});

document.getElementById("btn-copy-report").addEventListener("click", async () => {
  if (!lastResult || !lastResult.has_estimate) return showToast("Önce bir değerleme hesaplayın.");
  const e = lastResult.estimate;
  const ltTxt = document.getElementById("f-lt").selectedOptions[0].textContent;
  const ptTxt = document.getElementById("f-pt").selectedOptions[0].textContent;
  const dSuffix = (txt, dVal) => (lastResult.is_land && dVal ? ` • ${Number(dVal).toLocaleString("tr-TR")} TL/dönüm` : "");
  const sqmModeTxt = lastResult.is_land ? "" : (lastResult.sqm_mode === "gross" ? " Brüt" : (lastResult.sqm_mode === "net" ? " Net" : ""));
  const lines = [
    `🏛 *İMZA GYO — HIZLI PİYASA DEĞERLEME ÖZETİ*`,
    `📍 Kapsam: ${lastResult.scope_label} (${lastResult.sample_count} güncel emsal)`,
    `🏠 Nitelik: ${ltTxt} ${ptTxt} • ${e.sqm} m²${sqmModeTxt}`,
    ``,
    `🟢 Hızlı Satış Bandı: *${fmtTL(e.quick_sale_price)}* (${Number(e.m2_low).toLocaleString("tr-TR")} TL/m²${dSuffix("", e.donum_low)})`,
    `🏆 Adil Piyasa Değeri: *${fmtTL(e.fair_price)}* (${Number(e.m2_median).toLocaleString("tr-TR")} TL/m²${dSuffix("", e.donum_median)})`,
    `🟠 Liste Üst Bandı: *${fmtTL(e.list_price)}* (${Number(e.m2_high).toLocaleString("tr-TR")} TL/m²${dSuffix("", e.donum_high)})`,
  ];
  if (e.est_rent > 0) {
    lines.push(`🔑 Tahmini Aylık Kira: ${fmtTL(e.est_rent)}${e.amort_years ? ` • Amortisman: ~${e.amort_years} yıl` : ""}`);
  }
  if (Array.isArray(lastResult.nearby_pois) && lastResult.nearby_pois.length) {
    const poiBits = lastResult.nearby_pois.slice(0, 5).map((p) => `${p.icon} ${p.name} (${p.distance_m} m)`);
    lines.push(`🏛 Çevre Odakları: ${poiBits.join(" • ")}`);
  }
  await navigator.clipboard.writeText(lines.join("\n"));
  showToast("✅ Ekspertiz özeti panoya kopyalandı!");
});

if (apiKey) runValuation();
else document.getElementById("auth-overlay").classList.remove("hidden");
