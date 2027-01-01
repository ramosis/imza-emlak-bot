// -------------------- PİYASA RADARI & CANLI HARİTA --------------------
let _mktMapInst = null;

async function loadMarket() {
  const st = document.getElementById("stage");
  st.innerHTML = `<div class="empty">${t("mkt_loading")}</div>`;
  if (_mktMapInst) {
    try { _mktMapInst.remove(); } catch {}
    _mktMapInst = null;
  }
  const qs = new URLSearchParams({
    uid,
    listing_type: document.getElementById("mkt-lt").value,
    property_type: document.getElementById("mkt-pt").value,
    age_bucket: document.getElementById("mkt-age").value,
    in_site: document.getElementById("mkt-site").value,
    rooms: document.getElementById("mkt-rooms").value,
    sqm_mode: document.getElementById("mkt-sqm-mode").value,
    days: document.getElementById("mkt-days").value,
    source: document.getElementById("mkt-source").value,
  });
  const resp = await fetch(`/api/market-index?${qs.toString()}`, { headers: apiHeaders() });
  const data = await resp.json();
  if (!data.ok) { st.innerHTML = `<div class="empty">${t("mkt_empty")}</div>`; return; }
  const s = data.summary || {};
  const nbs = data.by_neighborhood || [];
  const nbInsights = data.neighborhood_insights || [];
  const ages = data.by_age || [];
  const builders = data.by_builder || [];
  const features = data.by_feature || [];
  const pts = data.map_points || [];
  if (!s.total_samples) {
    st.innerHTML = `<div class="empty">${t("mkt_empty")}</div>`;
    return;
  }
  const maxNbM2 = Math.max(...nbs.map(x => x.median_m2 || 0), 1);
  const nbRows = nbs.map(n => {
    const pct = Math.max(8, Math.round((n.median_m2 / maxNbM2) * 100));
    const amortTxt = n.amort_years > 0 ? ` • ⏱ ${t("mkt_amort")}: <b>${n.amort_years} ${t("mkt_yr")}</b>` : "";
    return `
      <div style="padding:5px 0;border-bottom:1px solid rgba(255,255,255,0.06);">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;">
          <span style="font-size:12px;font-weight:700;">${esc(n.neighborhood)} <span class="meta">(${n.count})</span></span>
          <span style="font-size:12px;font-weight:700;color:#e5c67e;">${Number(n.median_m2).toLocaleString("tr-TR")} TL/m²</span>
        </div>
        <div class="bar-track"><div class="bar-fill" style="width:${pct}%;"></div></div>
        <div class="meta" style="font-size:10px;margin-top:2px;">Min ${Number(n.min_m2).toLocaleString("tr-TR")} – Max ${Number(n.max_m2).toLocaleString("tr-TR")} TL/m²${amortTxt}</div>
      </div>`;
  }).join("") || `<div class="meta">${t("mkt_empty")}</div>`;

  const ageRows = ages.map(a => {
    const vsz = a.bucket !== "0" && a.vs_zero_pct
      ? ` <span style="color:${a.vs_zero_pct < 0 ? "#fca5a5" : "#86efac"};font-weight:600;">(${a.vs_zero_pct > 0 ? "+" : ""}${a.vs_zero_pct}%)</span>`
      : "";
    return `
    <div class="meta" style="display:flex;justify-content:space-between;padding:4px 0;border-bottom:1px solid rgba(255,255,255,0.06);">
      <span><b>${esc(a.label)}</b> (${a.count})</span>
      <span style="color:#e5c67e;font-weight:700;">${Number(a.median_m2).toLocaleString("tr-TR")} TL/m²${vsz}</span>
    </div>`;
  }).join("");

  const insightRows = nbInsights.map(ni => {
    const sign = ni.vs_city_pct > 0 ? `+${ni.vs_city_pct}%` : `${ni.vs_city_pct}%`;
    const cCol = ni.vs_city_pct >= 8 ? "#86efac" : (ni.vs_city_pct <= -8 ? "#fca5a5" : "#e5c67e");
    const gapTxt = ni.new_old_gap_pct != null ? ` • 0–5 vs 16+ makas: <b>%${ni.new_old_gap_pct}</b>` : "";
    const popTxt = ni.old_popularity_label ? ` • ${esc(ni.old_popularity_label)}` : "";
    return `
      <div class="meta" style="padding:5px 0;border-bottom:1px solid rgba(255,255,255,0.06);">
        <div style="display:flex;justify-content:space-between;gap:6px;">
          <span><b>${esc(ni.neighborhood)}</b> (${ni.count})</span>
          <span style="color:${cCol};font-weight:700;">Kütahya'ya göre ${sign}</span>
        </div>
        <div style="font-size:10px;opacity:.9;margin-top:2px;">
          ${ni.new_m2 ? `0–5y: ${Number(ni.new_m2).toLocaleString("tr-TR")} TL/m²` : ""}${ni.old_m2 ? ` • 16+y: ${Number(ni.old_m2).toLocaleString("tr-TR")} TL/m²` : ""}${gapTxt}${popTxt}
        </div>
      </div>`;
  }).join("");

  const bldRows = builders.map(b => `
    <div class="meta" style="display:flex;justify-content:space-between;padding:4px 0;border-bottom:1px solid rgba(255,255,255,0.06);">
      <span><b>${esc(b.builder_name)}</b> (${b.count}) <span style="opacity:.75;">${esc((b.neighborhoods || []).join(", "))}</span></span>
      <span style="color:#e5c67e;font-weight:700;">${Number(b.median_m2).toLocaleString("tr-TR")} TL/m²</span>
    </div>`).join("");

  const featRows = features.map(f => {
    const sign = f.delta_pct > 0 ? `+${f.delta_pct}%` : `${f.delta_pct}%`;
    const col = f.delta_pct <= -10 ? "#fca5a5" : (f.delta_pct >= 8 ? "#86efac" : "#e5c67e");
    return `<div class="meta" style="display:flex;justify-content:space-between;padding:4px 0;border-bottom:1px solid rgba(255,255,255,0.06);">
      <span>${esc(f.label)} (${f.count})</span>
      <span style="color:${col};font-weight:700;">${Number(f.median_m2).toLocaleString("tr-TR")} TL/m² (${sign})</span>
    </div>`;
  }).join("");

  const sitePremTxt = s.site_median_m2 && s.std_median_m2
    ? `${s.site_premium_pct >= 0 ? "+" : ""}${s.site_premium_pct}%`
    : "—";
  const sc = s.source_counts || {};
  const srcSub = [
    `👤${sc.fsbo || 0}`,
    `🏢${sc.agency || 0}`,
    sc.builder ? `🏗${sc.builder}` : "",
    sc.bank ? `🏦${sc.bank}` : "",
    `🏠${sc.portfolio || 0}`,
  ].filter(Boolean).join(" • ");

  const sqmModeVal = s.sqm_mode || (data.filters && data.filters.sqm_mode) || "net";
  const isOnlyLandMkt = s.sqm_summary && Number(s.sqm_summary.land || 0) === Number(s.total_samples || 0);
  const medSqmModeTxt = isOnlyLandMkt ? "" : (sqmModeVal === "gross" ? " (Brüt)" : " (Net)");
  const estConvCount = s.sqm_summary ? Number(s.sqm_summary.est_converted || 0) : 0;
  const convHintHtml = (!isOnlyLandMkt && estConvCount > 0)
    ? `<div class="meta" style="color:#fde68a;margin-bottom:4px;">📐 ${estConvCount} konut emsali Kütahya oranı (0,875) ile ${sqmModeVal === "gross" ? "Brüt'e" : "Net'e"} normalize edildi.</div>`
    : "";
  st.innerHTML = `<div class="list-scroll">
    <div class="kpi-grid">
      <div class="kpi"><div class="kpi-num">${Number(s.median_m2 || 0).toLocaleString("tr-TR")}</div><div class="meta">${t("mkt_med_m2")}${medSqmModeTxt}</div></div>
      <div class="kpi"><div class="kpi-num">${s.total_samples || 0}</div><div class="meta">${t("mkt_samples")} (${srcSub})</div></div>
      <div class="kpi"><div class="kpi-num">${sitePremTxt}</div><div class="meta">${t("mkt_site_prem")} (${s.site_count || 0} vs ${s.std_count || 0})</div></div>
      <div class="kpi"><div class="kpi-num">${s.mapped_count || 0}</div><div class="meta">${t("mkt_mapped")}</div></div>
    </div>
    <div class="prop-row" style="flex-direction:column;align-items:stretch;">
      <div class="prop-code">${t("mkt_map_head")} (${pts.length})</div>
      ${convHintHtml}
      ${pts.length ? `<div id="mkt-map"></div>` : `<div class="meta">${t("mkt_map_empty")}</div>`}
    </div>
    <div class="prop-row" style="flex-direction:column;align-items:stretch;">
      <div class="prop-code">${t("mkt_nb_head")}</div>
      ${nbRows}
    </div>
    ${ages.length ? `<div class="prop-row" style="flex-direction:column;align-items:stretch;"><div class="prop-code">${t("mkt_age_head")}</div>${ageRows}</div>` : ""}
    ${insightRows ? `<div class="prop-row" style="flex-direction:column;align-items:stretch;"><div class="prop-code">🧭 MAHALLE AYRIŞMASI & ESKİ BİNA POPÜLARİTESİ</div>${insightRows}</div>` : ""}
    ${featRows ? `<div class="prop-row" style="flex-direction:column;align-items:stretch;"><div class="prop-code">${t("mkt_feat_head")}</div>${featRows}</div>` : ""}
    ${builders.length ? `<div class="prop-row" style="flex-direction:column;align-items:stretch;"><div class="prop-code">${t("mkt_builder_head")}</div>${bldRows}</div>` : ""}
    <div class="prop-row" style="flex-direction:column;align-items:stretch;">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;flex-wrap:wrap;margin-bottom:6px;">
        <div class="prop-code">🏢 EMLAK FİRMASI KARNESİ</div>
        <div style="display:flex;gap:5px;flex-wrap:wrap;">
          <input id="ag-sc-q" placeholder="Firma / mahalle..." oninput="scheduleAgencyScorecard()" style="padding:4px 7px;border-radius:6px;border:1px solid var(--border);background:#0e1116;color:var(--fg);font-size:11px;width:130px;" />
          <select id="ag-sc-sort" onchange="loadAgencyScorecard()" style="padding:4px 6px;border-radius:6px;border:1px solid var(--border);background:#0e1116;color:var(--fg);font-size:11px;">
            <option value="count">En Çok İlan</option>
            <option value="drops">En Çok İndirim</option>
            <option value="days">En Uzun Süre</option>
            <option value="pps">En Yüksek TL/m²</option>
          </select>
        </div>
      </div>
      <div id="agency-scorecard-body" class="meta">Yükleniyor...</div>
    </div>
  </div>`;

  loadAgencyScorecard();

  if (pts.length && window.L) {
    const mapEl = document.getElementById("mkt-map");
    if (mapEl) {
      _mktMapInst = window.L.map(mapEl).setView([pts[0].lat, pts[0].lng], 13);
      window.L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
        attribution: "&copy; OpenStreetMap",
        maxZoom: 18,
      }).addTo(_mktMapInst);
      const bounds = [];
      pts.forEach(pt => {
        const color = pt.band === "deal" ? "#22c55e" : (pt.band === "high" ? "#f87171" : "#e5c67e");
        const marker = window.L.circleMarker([pt.lat, pt.lng], {
          radius: 7,
          fillColor: color,
          color: "#0e1116",
          weight: 1.5,
          opacity: 1,
          fillOpacity: 0.9,
        }).addTo(_mktMapInst);
        const sign = pt.delta_pct > 0 ? `+${pt.delta_pct}%` : `${pt.delta_pct}%`;
        const mktKindMap = { net: " Net", est_net: " Net*", gross: " Brüt", est_gross: " Brüt*" };
        const ptSqmLbl = mktKindMap[pt.sqm_kind] || "";
        marker.bindPopup(
          `<b>${esc(pt.title)}</b><br/>` +
          `${esc(pt.neighborhood)} • ${pt.sqm} m²${ptSqmLbl}${pt.price_date ? " • 🗓 " + esc(pt.price_date) : ""}<br/>` +
          `<b>${Number(pt.price).toLocaleString("tr-TR")} TL</b> (${Number(pt.price_per_sqm).toLocaleString("tr-TR")} TL/m², ${sign})`
        );
        bounds.push([pt.lat, pt.lng]);
      });
      if (bounds.length > 1) _mktMapInst.fitBounds(bounds, { padding: [18, 18], maxZoom: 15 });
    }
  }
}

let _agScTimer = null;
function scheduleAgencyScorecard() {
  clearTimeout(_agScTimer);
  _agScTimer = setTimeout(loadAgencyScorecard, 220);
}

async function loadAgencyScorecard() {
  const body = document.getElementById("agency-scorecard-body");
  if (!body) return;
  const sortEl = document.getElementById("ag-sc-sort");
  const qEl = document.getElementById("ag-sc-q");
  const qs = new URLSearchParams({
    uid,
    listing_type: document.getElementById("mkt-lt").value,
    property_type: document.getElementById("mkt-pt").value,
    sqm_mode: document.getElementById("mkt-sqm-mode").value,
    days: document.getElementById("mkt-days").value,
    sort: sortEl ? sortEl.value : "count",
    q: qEl ? qEl.value.trim() : "",
  });
  try {
    const resp = await fetch(`/api/agency-scorecard?${qs.toString()}`, { headers: apiHeaders() });
    const data = await resp.json();
    if (!data.ok || !(data.firms || []).length) {
      body.innerHTML = `<div class="meta">Bu filtre için kayıtlı emlak firması bulunamadı.</div>`;
      return;
    }
    const sm = data.summary || {};
    const head = `<div class="meta" style="margin-bottom:6px;color:#cbd5e1;">
      <b>${sm.total_firms || 0}</b> firma • <b>${sm.total_listings || 0}</b> ilan (${sm.active_listings || 0} aktif / ${sm.inactive_listings || 0} kalkan) •
      ort. <b>${sm.avg_days_all || 0} gün</b> • indirim yapan: <b>${sm.firms_with_drops || 0}</b> firma (%${sm.overall_drop_rate_pct || 0})
    </div>`;
    const rows = data.firms.map(f => {
      const dropTxt = f.drop_count > 0
        ? `<span style="color:#86efac;font-weight:700;">📉 ${f.drop_count} indirim (%${f.drop_rate_pct}, ort. ${f.avg_drop_pct}%)</span>`
        : `<span class="meta">İndirim yok</span>`;
      const riseTxt = f.rise_count > 0 ? ` • <span style="color:#fca5a5;">📈 ${f.rise_count} artış</span>` : "";
      const ppsTxt = f.median_pps ? ` • ${Number(f.median_pps).toLocaleString("tr-TR")} TL/m²` : "";
      const nbTxt = (f.neighborhoods || []).length ? esc(f.neighborhoods.join(", ")) : "-";
      const srcIcon = f.source === "builder" ? "🏗" : (f.source === "bank" ? "🏦" : "🏢");
      return `
        <div style="padding:6px 0;border-bottom:1px solid rgba(255,255,255,0.06);">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;flex-wrap:wrap;">
            <span style="font-size:12px;font-weight:700;">${srcIcon} ${esc(f.agency_name)} <span class="meta">(${f.total_listings} ilan • ${f.active_listings} aktif)</span></span>
            <span style="font-size:10px;padding:2px 6px;border-radius:99px;background:rgba(201,164,92,0.14);color:#e5c67e;font-weight:600;">${esc(f.behavior_tag)}</span>
          </div>
          <div class="meta" style="font-size:11px;margin-top:2px;">
            ⏱ Ort. <b>${f.avg_days}</b> gün (med ${f.median_days}g, maks ${f.max_days}g)${ppsTxt}
          </div>
          <div class="meta" style="font-size:11px;margin-top:2px;">
            ${dropTxt}${riseTxt} • 📍 ${nbTxt}
          </div>
        </div>`;
    }).join("");
    body.innerHTML = head + rows;
  } catch {
    body.innerHTML = `<div class="meta">Karne yüklenemedi.</div>`;
  }
}

// -------------------- OFİS ÖZETİ & YAYIN KUYRUĞU --------------------
async function loadOverview() {
  const st = document.getElementById("stage");
  st.innerHTML = `<div class="empty">${t("stats_loading")}</div>`;
  const resp = await fetch(`/api/office-overview?uid=${encodeURIComponent(uid)}`, { headers: apiHeaders() });
  const data = await resp.json();
  if (!data.ok) { st.innerHTML = `<div class="empty">${t("stats_err")}</div>`; return; }
  if (data.lang && data.lang !== uiLang) {
    uiLang = data.lang;
    applyMiniAppLang();
  }
  const s = data.stats || {};
  const p = data.publish || {};
  const w = data.weekly_report || {};
  const wAdvs = w.advisors || [];
  const weeklyHtml = wAdvs.map(a => `
    <div class="meta" style="display:flex;justify-content:space-between;gap:8px;padding:4px 0;border-bottom:1px solid rgba(255,255,255,0.06);">
      <span><b>${esc(a.full_name)}</b></span>
      <span>📞 ${a.fsbo_actions || 0} • 📅 ${a.appointments || 0} • 🏠 ${a.props_added || 0} (🏆 ${a.props_sold || 0}) • 👥 ${a.reqs_added || 0}</span>
    </div>`).join("") || `<div class="meta">${t("weekly_empty")}</div>`;
  const tasks = (data.photo_tasks || []).map(task => `<div class="meta">📸 ${esc(task.property_code)} — ${esc(task.property_title)}</div>`).join("") || `<div class="meta">${t("photo_tasks_empty")}</div>`;
  st.innerHTML = `<div class="list-scroll">
    <div class="kpi-grid">
      <div class="kpi"><div class="kpi-num">${s.active_properties || 0}</div><div class="meta">${t("kpi_props")}</div></div>
      <div class="kpi"><div class="kpi-num">${s.active_requests || 0}</div><div class="meta">${t("kpi_reqs")}</div></div>
      <div class="kpi"><div class="kpi-num">${s.fsbo_open || 0}</div><div class="meta">${t("kpi_fsbo")}</div></div>
      <div class="kpi"><div class="kpi-num">${s.seller_leads || 0}</div><div class="meta">${t("kpi_sellers")}</div></div>
      <div class="kpi"><div class="kpi-num">${p.pending || 0} / ${p.sent_today || 0}</div><div class="meta">${t("kpi_pub")}</div></div>
      <div class="kpi"><div class="kpi-num">${p.whatsapp_remaining ?? 50}/50</div><div class="meta">${t("kpi_wa")}</div></div>
    </div>
    <div class="prop-row" style="flex-direction:column;align-items:stretch;">
      <div class="prop-code">${t("weekly_head")}</div>
      ${weeklyHtml}
    </div>
    <div class="prop-row" style="flex-direction:column;align-items:stretch;">
      <div class="prop-code">${t("photo_tasks_head")} (${(data.photo_tasks || []).length})</div>
      ${tasks}
    </div>
  </div>`;
}

