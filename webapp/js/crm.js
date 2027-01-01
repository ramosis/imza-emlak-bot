// -------------------- MÜŞTERİ TALEPLERİ --------------------
async function loadRequests() {
  const st = document.getElementById("stage");
  st.innerHTML = `<div class="empty">${t("reqs_loading")}</div>`;
  const resp = await fetch(`/api/requests?uid=${encodeURIComponent(uid)}`, { headers: apiHeaders() });
  const data = await resp.json();
  const items = data.items || [];
  if (!items.length) { st.innerHTML = `<div class="empty">${t("reqs_empty")}</div>`; return; }
  const html = items.map(r => {
    const sMin = Number(r.min_sqm || 0);
    const sMax = Number(r.max_sqm || 0);
    const sMode = r.sqm_mode === "gross" ? t("sqm_gross_opt") : t("sqm_net_opt");
    const sqmBadge = (sMin > 0 || sMax > 0)
      ? ` • 📐 ${sMin > 0 && sMax > 0 ? `${sMin}–${sMax}` : (sMin > 0 ? `${sMin}+` : `≤${sMax}`)} ${sMode}`
      : "";
    return `
    <div class="prop-row" style="flex-direction:column;align-items:stretch;">
      <div style="display:flex;justify-content:space-between;align-items:center;">
        <span class="prop-code">#${r.id} • ${r.client_name}</span>
        <span class="meta">${r.listing_type === 'kiralik' ? `🔑 ${t("rent_lbl")}` : `🏷 ${t("sale_lbl")}`} • ${r.property_type || 'Daire'}</span>
      </div>
      <div class="meta">📍 ${r.neighborhood || r.district || '-'} • 🛏 ${r.rooms || t("any_lbl")}${sqmBadge} • 💰 ${t("lbl_max")} ${Number(r.max_price || 0).toLocaleString("tr-TR")} TL</div>
      <div class="meta">📞 ${r.phone || '-'} • 🎯 ${t("lbl_matched_props")} <b>${r.matched_count || 0}</b></div>
      <div class="form-row" style="margin-top:4px;">
        <button class="act contacted" onclick="viewReqMatches(${r.id})">${t("btn_view_matches")}</button>
        <button class="act agency" onclick="closeRequest(${r.id})">${t("btn_close")}</button>
      </div>
    </div>`;
  }).join("");
  st.innerHTML = `<div class="list-scroll">${html}</div>`;
}

async function viewReqMatches(reqId) {
  const st = document.getElementById("stage");
  st.innerHTML = `<div class="empty">${t("matches_loading")}</div>`;
  const resp = await fetch(`/api/requests/${reqId}/matches?uid=${encodeURIComponent(uid)}`, { headers: apiHeaders() });
  const data = await resp.json();
  if (!data.ok) { loadRequests(); return; }
  const props = (data.properties || []).map(p =>
    `<div class="prop-row" style="cursor:pointer;" onclick="setHub('listings');openListingDetail(${p.id})"><div class="prop-info"><div class="prop-code">${p.code}</div><div class="title">${p.title}</div><div class="meta">💰 ${Number(p.price||0).toLocaleString('tr-TR')} TL • 📍 ${p.neighborhood || p.district}</div></div></div>`
  ).join("") || `<div class="meta">${t("empty_matched_props")}</div>`;
  const fsbos = (data.fsbo || []).map(f =>
    `<div class="prop-row"><div class="prop-info"><div class="prop-code">${t("fsbo_cand")} #${f.id}</div><div class="title">${f.title}</div><div class="meta">💰 ${Number(f.price||0).toLocaleString('tr-TR')} TL • 📞 ${f.advertiser_phone || '-'} • 📍 ${f.location_text}</div></div>${f.url ? `<button class="nav-btn" type="button" onclick="openExternal('${(f.url || "").replace(/'/g, "\\'")}')">${t("btn_open")}</button>` : ""}</div>`
  ).join("") || `<div class="meta">${t("empty_matched_fsbo")}</div>`;
  st.innerHTML = `<div class="list-scroll"><button class="nav-btn" onclick="loadRequests()">${t("btn_back_reqs")}</button><div class="prop-code">${t("head_matched_props")}</div>${props}<div class="prop-code">${t("head_matched_fsbo")}</div>${fsbos}</div>`;
}

async function closeRequest(reqId) {
  await fetch(`/api/requests/${reqId}/close`, {
    method: "POST", headers: apiHeaders({ "Content-Type": "application/json" }), body: JSON.stringify({ telegram_user_id: parseInt(uid, 10) || 0 })
  });
  loadRequests();
}

function openNewRequest() {
  document.getElementById("stage").innerHTML = `
    <div class="card"><div class="card-body">
      <div style="display:flex;justify-content:space-between;align-items:center;">
        <span class="prop-code">${t("new_req_head")}</span>
        <button class="nav-btn" onclick="loadRequests()">${t("btn_cancel")}</button>
      </div>
      <div class="form-grid">
        <input id="rq-name" placeholder="${t("ph_client")}" />
        <input id="rq-phone" placeholder="${t("ph_phone")}" />
        <div class="form-row">
          <select id="rq-lt"><option value="satilik">${t("sale_lbl")}</option><option value="kiralik">${t("rent_lbl")}</option></select>
          <select id="rq-pt"><option value="Daire">Daire</option><option value="Villa">Villa</option><option value="Arsa">Arsa</option><option value="Tarla">Tarla</option><option value="İş Yeri">İş Yeri</option><option value="Farketmez">${t("any_lbl")}</option></select>
        </div>
        <div class="form-row">
          <input id="rq-nb" placeholder="${t("ph_nb_req")}" />
          <input id="rq-rooms" placeholder="${t("ph_rooms_ex")}" />
        </div>
        <div class="form-row" style="grid-template-columns:1fr 1fr 1fr;display:grid;gap:6px;">
          <select id="rq-sqm-mode"><option value="net">${t("sqm_net_opt")}</option><option value="gross">${t("sqm_gross_opt")}</option></select>
          <input id="rq-min-sqm" type="number" min="0" placeholder="${t("ph_min_sqm")}" />
          <input id="rq-max-sqm" type="number" min="0" placeholder="${t("ph_max_sqm")}" />
        </div>
        <input id="rq-price" type="number" placeholder="${t("ph_budget")}" />
        <button class="act contacted" onclick="createRequest()">${t("btn_save_req")}</button>
        <div id="rq-msg" class="meta"></div>
      </div>
    </div></div>`;
}

async function createRequest() {
  const payload = {
    telegram_user_id: parseInt(uid, 10) || 0,
    client_name: document.getElementById("rq-name").value.trim(),
    phone: document.getElementById("rq-phone").value.trim(),
    listing_type: document.getElementById("rq-lt").value,
    property_type: document.getElementById("rq-pt").value,
    neighborhood: document.getElementById("rq-nb").value.trim(),
    rooms: document.getElementById("rq-rooms").value.trim(),
    sqm_mode: document.getElementById("rq-sqm-mode").value,
    min_sqm: parseInt(document.getElementById("rq-min-sqm").value || "0", 10) || 0,
    max_sqm: parseInt(document.getElementById("rq-max-sqm").value || "0", 10) || 0,
    max_price: parseInt(document.getElementById("rq-price").value || "0", 10),
  };
  if (!payload.client_name) { document.getElementById("rq-msg").textContent = t("warn_client"); return; }
  const resp = await fetch("/api/requests", {
    method: "POST", headers: apiHeaders({ "Content-Type": "application/json" }), body: JSON.stringify(payload)
  });
  const data = await resp.json();
  if (data.ok) loadRequests();
  else document.getElementById("rq-msg").textContent = t("err_save");
}

// -------------------- SATICI BAŞVURULARI --------------------
async function loadSellers() {
  const st = document.getElementById("stage");
  st.innerHTML = `<div class="empty">${t("sellers_loading")}</div>`;
  const resp = await fetch(`/api/seller-leads?uid=${encodeURIComponent(uid)}`, { headers: apiHeaders() });
  const data = await resp.json();
  const items = data.items || [];
  if (!items.length) { st.innerHTML = `<div class="empty">${t("sellers_empty")}</div>`; return; }
  const html = items.map(s => `
    <div class="prop-row" style="flex-direction:column;align-items:stretch;">
      <div style="display:flex;justify-content:space-between;"><span class="prop-code">#${s.id} • ${s.name}</span><span class="meta">${s.listing_type}</span></div>
      <div class="meta">📍 ${s.district || '-'} • 📞 ${s.phone || '-'}</div>
      <div class="meta">${s.details || ''}</div>
      <div class="form-row" style="margin-top:4px;">
        <button class="act contacted" onclick="sellerAct(${s.id}, 'convert')">${t("btn_convert_prop")}</button>
        <button class="act agency" onclick="sellerAct(${s.id}, 'close')">${t("btn_close")}</button>
      </div>
    </div>`).join("");
  st.innerHTML = `<div class="list-scroll">${html}</div>`;
}

async function sellerAct(leadId, action) {
  const resp = await fetch(`/api/seller-leads/${leadId}/action`, {
    method: "POST", headers: apiHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ telegram_user_id: parseInt(uid, 10) || 0, action })
  });
  const data = await resp.json();
  if (action === "convert" && data.ok && data.property) {
    setHub("listings", document.querySelectorAll(".tabs .tab-btn")[1]);
    openListingDetail(data.property.id);
  } else {
    loadSellers();
  }
}

// -------------------- BÖLGE ÖNERİ (NEIGHBORHOOD GRAPH) --------------------
async function loadRecs() {
  const src = document.getElementById("rec-source").value;
  const st = document.getElementById("stage");
  st.innerHTML = `<div class="empty">${t("recs_loading")}</div>`;
  const resp = await fetch(`/api/fsbo-recommendations?uid=${encodeURIComponent(uid)}&source=${encodeURIComponent(src)}`, { headers: apiHeaders() });
  const data = await resp.json();
  const recs = data.recommendations || [];
  if (!recs.length) { st.innerHTML = `<div class="empty">${t("recs_empty")}</div>`; return; }
  const html = recs.map((r, i) => `
    <div class="prop-row" style="justify-content:space-between;">
      <div>
        <div class="prop-code">#${i + 1} • ${r.target}</div>
        <div class="meta">${t("rec_spill")} ${Math.round(r.spillover * 100)}% • ${t("rec_density")} ${Math.round(r.density_factor * 100)}% • ${t("rec_public")} +${Math.round(r.public_bonus * 100)}%</div>
        <div class="meta">${(r.reasons || []).join(", ")}</div>
      </div>
      <div class="price" style="font-size:16px;">${Math.round(r.score * 100)}</div>
    </div>`).join("");
  st.innerHTML = `<div class="list-scroll">${html}</div>`;
}

