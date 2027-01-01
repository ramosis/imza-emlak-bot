// -------------------- PORTFÖY YÖNETİMİ & SUNUM KARTLARI --------------------
function resetListingFilters() {
  document.getElementById("q-search").value = "";
  document.getElementById("pt-filter").value = "";
  document.getElementById("lt-filter").value = "";
  document.getElementById("st-filter").value = "aktif";
  document.getElementById("prop-rooms-filter").value = "";
  document.getElementById("prop-min-price").value = "";
  document.getElementById("prop-max-price").value = "";
  if (document.getElementById("prop-sqm-mode")) document.getElementById("prop-sqm-mode").value = "net";
  if (document.getElementById("prop-min-sqm")) document.getElementById("prop-min-sqm").value = "";
  if (document.getElementById("prop-max-sqm")) document.getElementById("prop-max-sqm").value = "";
  loadListings();
}


function openLightboxProp(startIdx = 0) {
  const p = propCards[propIdx];
  if (!p) return;
  const photos = (p.photo_urls && p.photo_urls.length) ? p.photo_urls : (p.cover_url ? [p.cover_url] : []);
  openLightbox(photos, p.photo_labels || [], startIdx);
}

function openLightbox(photos, labels, startIdx = 0) {
  if (!photos || !photos.length) return;
  lbPhotos = photos;
  lbLabels = labels || [];
  lbIdx = Math.max(0, Math.min(startIdx, photos.length - 1));
  renderLightbox();
  document.getElementById("lightbox").classList.remove("hidden");
}

function closeLightbox(ev) {
  if (ev && ev.target && ev.target.tagName === "BUTTON") return;
  if (ev && ev.target && ev.target.tagName === "IMG") return;
  document.getElementById("lightbox").classList.add("hidden");
}

function shiftLightbox(delta, ev) {
  if (ev) ev.stopPropagation();
  if (lbPhotos.length <= 1) return;
  lbIdx = (lbIdx + delta + lbPhotos.length) % lbPhotos.length;
  renderLightbox();
}

function renderLightbox() {
  const img = document.getElementById("lb-img");
  const ctr = document.getElementById("lb-counter");
  const ttl = document.getElementById("lb-title");
  img.src = lbPhotos[lbIdx] || "";
  ctr.textContent = `${lbIdx + 1} / ${lbPhotos.length}`;
  ttl.textContent = lbLabels[lbIdx] || "";
}

function setListingsView(view) {
  listingsView = view;
  document.getElementById("btn-view-cards").classList.toggle("active", view === "cards");
  document.getElementById("btn-view-list").classList.toggle("active", view === "list");
  syncNavChrome();
  if (view === "cards") renderPropCard();
  else loadListings();
}

function toggleClientMode(enable, pinPropId = 0) {
  clientMode = Boolean(enable);
  if (clientMode) {
    currentHub = "listings";
    listingsView = "cards";
    document.querySelectorAll(".tabs .tab-btn").forEach(b => b.classList.remove("active"));
    const ltBtn = document.querySelector('.tabs .tab-btn[data-hub="listings"]');
    if (ltBtn) ltBtn.classList.add("active");
    document.getElementById("btn-view-cards").classList.add("active");
    document.getElementById("btn-view-list").classList.remove("active");
  }
  syncNavChrome();
  loadListings(pinPropId);
}

function setClientLt(lt, btn) {
  clientLt = lt;
  document.querySelectorAll("#client-filter-row .focus-btn").forEach(b => b.classList.remove("active"));
  if (btn) btn.classList.add("active");
  loadListings();
}

const LAND_PROP_TYPES = new Set(["Arsa", "Tarla", "Bağ & Bahçe", "Zeytinlik"]);

function ltLabel(lt) {
  const k = String(lt || "satilik").toLowerCase();
  if (k === "kiralik") return `🔑 ${t("rent_lbl")}`;
  if (k === "devren_satilik") return `🏪 ${t("devren_sale_lbl")}`;
  if (k === "devren_kiralik") return `🏪 ${t("devren_rent_lbl")}`;
  if (k === "kat_karsiligi") return `🏗 ${t("kat_karsiligi_lbl")}`;
  return `🏷 ${t("sale_lbl")}`;
}

function togglePropTypeFields(prefix) {
  const ptEl = document.getElementById(`${prefix}-pt`);
  const isLand = ptEl ? LAND_PROP_TYPES.has(ptEl.value) : false;
  document.querySelectorAll(`.${prefix}-bldg-only`).forEach(el => el.classList.toggle("hidden", isLand));
  document.querySelectorAll(`.${prefix}-land-only`).forEach(el => el.classList.toggle("hidden", !isLand));
}

function buildListingsQuery(offset = 0, limitOverride = BATCH_SIZE) {
  const q = clientMode ? document.getElementById("client-q").value.trim() : document.getElementById("q-search").value.trim();
  const status = clientMode ? "aktif" : document.getElementById("st-filter").value;
  const lt = clientMode ? clientLt : document.getElementById("lt-filter").value;
  const pt = clientMode
    ? (document.getElementById("client-pt") ? document.getElementById("client-pt").value : "")
    : (document.getElementById("pt-filter") ? document.getElementById("pt-filter").value : "");
  const rooms = clientMode ? "" : (document.getElementById("prop-rooms-filter") ? document.getElementById("prop-rooms-filter").value : "");
  const minP = clientMode ? "" : (document.getElementById("prop-min-price") ? document.getElementById("prop-min-price").value.trim() : "");
  const maxP = clientMode ? "" : (document.getElementById("prop-max-price") ? document.getElementById("prop-max-price").value.trim() : "");
  const sqmMode = clientMode ? "net" : (document.getElementById("prop-sqm-mode") ? document.getElementById("prop-sqm-mode").value : "net");
  const minSqm = clientMode ? "" : (document.getElementById("prop-min-sqm") ? document.getElementById("prop-min-sqm").value.trim() : "");
  const maxSqm = clientMode ? "" : (document.getElementById("prop-max-sqm") ? document.getElementById("prop-max-sqm").value.trim() : "");
  const qs = new URLSearchParams({
    uid,
    status,
    q,
    listing_type: lt,
    property_type: pt,
    rooms,
    min_price: minP,
    max_price: maxP,
    sqm_mode: sqmMode,
    min_sqm: minSqm,
    max_sqm: maxSqm,
    limit: String(limitOverride),
    offset: String(Math.max(0, offset)),
    client_mode: clientMode ? "1" : "0",
  });
  return qs;
}

async function loadListings(pinPropId = 0) {
  const gen = ++propDeckGen;
  propFetching = false;
  propDir = 1;
  syncNavChrome();
  const st = document.getElementById("stage");
  st.innerHTML = `<div class="empty">${t("listings_loading")}</div>`;
  const lim = pinPropId > 0 ? 0 : BATCH_SIZE;
  const resp = await fetch(`/api/listings?${buildListingsQuery(0, lim).toString()}`, { headers: apiHeaders() });
  const data = await resp.json();
  if (gen !== propDeckGen) return;
  if (data.lang && data.lang !== uiLang) {
    uiLang = data.lang;
    applyMiniAppLang();
  }
  const incoming = data.items || [];
  const srvTotal = Number(data.total ?? incoming.length);
  propCards = new Array(Math.max(srvTotal, incoming.length)).fill(null);
  propHasMore = placeBatchIntoDeck(propCards, incoming, 0, srvTotal);
  propTotal = propCards.length;
  propIdx = 0;
  if (pinPropId) {
    const foundIdx = propCards.findIndex(x => x && Number(x.id) === Number(pinPropId));
    if (foundIdx >= 0) propIdx = foundIdx;
  }
  propPhotoIdx = 0;
  if (listingsView === "cards" || clientMode) {
    renderPropCard();
  } else {
    renderListingsList();
  }
}

async function fetchPropSlice(offset, targetIdx) {
  if (currentHub !== "listings") return false;
  if (propFetchPromise) {
    await propFetchPromise;
    if (targetIdx != null && propCards[targetIdx]) return true;
  }
  propFetching = true;
  const gen = propDeckGen;
  propFetchPromise = (async () => {
    try {
      const resp = await fetch(`/api/listings?${buildListingsQuery(offset, BATCH_SIZE).toString()}`, { headers: apiHeaders() });
      const data = await resp.json();
      if (gen !== propDeckGen) return false;
      const incoming = data.items || [];
      const srvTotal = Number(data.total ?? propCards.length);
      const actualOffset = Number(data.offset ?? offset);
      propHasMore = placeBatchIntoDeck(propCards, incoming, actualOffset, srvTotal);
      propTotal = propCards.length;
      return incoming.length > 0;
    } catch {
      return false;
    } finally {
      propFetching = false;
      propFetchPromise = null;
    }
  })();
  return propFetchPromise;
}

async function loadMoreListingsList() {
  const firstNull = propCards.findIndex(x => x === null);
  if (firstNull < 0) return;
  await fetchPropSlice(firstNull);
  renderListingsList();
}

function openListingCardAt(index) {
  propIdx = Math.max(0, Math.min(index, propCards.length - 1));
  propPhotoIdx = 0;
  setListingsView("cards");
}

function renderListingsList() {
  const st = document.getElementById("stage");
  const loaded = propCards.map((p, i) => ({ p, i })).filter(x => Boolean(x.p));
  if (!loaded.length) { st.innerHTML = `<div class="empty">${t("listings_empty")}</div>`; return; }
  const html = loaded.map(({ p, i }) => {
    const m2Txt = (p.gross_sqm || p.net_sqm)
      ? `${t("gross")} ${p.gross_sqm || '-'} / ${t("net")} ${p.net_sqm || '-'} m²`
      : (p.area_sqm ? `${p.area_sqm} m²` : '-');
    return `
    <div class="prop-row" style="cursor:pointer;" onclick="openListingCardAt(${i})">
      <img class="prop-thumb" src="${p.cover_url || ''}" onerror="this.style.visibility='hidden'" />
      <div class="prop-info">
        <div class="prop-code">${p.code} • ${p.property_type} (${ltLabel(p.listing_type)})</div>
        <div class="title" style="white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${p.title}</div>
        <div class="meta">💰 ${Number(p.price || 0).toLocaleString("tr-TR")} ${p.currency || "TL"} • 📐 ${m2Txt} • 📍 ${p.neighborhood || p.district || '-'}</div>
      </div>
      <button class="nav-btn" type="button" onclick="event.stopPropagation();openListingDetail(${p.id})">✏️</button>
    </div>`;
  }).join("");
  const moreBtn = propHasMore
    ? `<button class="nav-btn" type="button" style="width:100%;margin-top:6px;" onclick="loadMoreListingsList()">${t("btn_load_more")}</button>`
    : "";
  st.innerHTML = `<div class="list-scroll">${html}${moreBtn}</div>`;
}

async function renderPropCard() {
  const st = document.getElementById("stage");
  updateCounter();
  if (!propCards.length) {
    st.innerHTML = `<div class="empty">${t("empty_props_cards")}</div>`;
    return;
  }
  if (propIdx >= propCards.length) propIdx = Math.max(0, propCards.length - 1);
  if (!propCards[propIdx]) {
    const offset = computeSliceOffset(propCards.length, propIdx, propDir);
    await fetchPropSlice(offset);
    if (!propCards.length) {
      st.innerHTML = `<div class="empty">${t("empty_props_cards")}</div>`;
      return;
    }
    if (!propCards[propIdx]) propIdx = nearestLoadedIndex(propCards, propIdx);
  }
  updateCounter();
  if (propHasMore && !propFetching) {
    const miss = findMissingNear(propCards, propIdx, propDir);
    if (miss) fetchPropSlice(miss.offset);
  }
  if (propCards.length > 1) {
    const pStep = propDir < 0 ? -1 : 1;
    const nxt = propCards[((propIdx + pStep) % propCards.length + propCards.length) % propCards.length];
    const nPh = (nxt && nxt.photo_urls && nxt.photo_urls[0]) || (nxt && nxt.cover_url) || "";
    if (nPh) { const pre = new Image(); pre.src = nPh; }
  }
  const p = propCards[propIdx];
  if (!p) {
    st.innerHTML = `<div class="empty">${t("empty_props_cards")}</div>`;
    return;
  }
  const photos = (p.photo_urls && p.photo_urls.length) ? p.photo_urls : (p.cover_url ? [p.cover_url] : []);
  const labels = p.photo_labels || [];
  if (propPhotoIdx >= photos.length) propPhotoIdx = 0;
  const curPhoto = photos[propPhotoIdx] || "";
  const curLbl = labels[propPhotoIdx] ? ` • ${labels[propPhotoIdx]}` : "";
  const imgHtml = curPhoto
    ? `<div class="img-wrap" style="cursor:zoom-in;" onclick="openLightboxProp(${propPhotoIdx})">
         <img class="card-img" src="${curPhoto}" onerror="this.parentElement.style.display='none'" />
         <div class="img-nav">
           ${photos.length > 1 ? `<button onclick="shiftPhoto(-1, event)">${t("prev_photo")}</button>` : "<span></span>"}
           <span class="img-badge">📷 ${propPhotoIdx + 1}/${photos.length}${esc(curLbl)} • ${t("tap_zoom")}</span>
           ${photos.length > 1 ? `<button onclick="shiftPhoto(1, event)">${t("next_photo")}</button>` : "<span></span>"}
         </div>
       </div>`
    : `<div class="img-wrap" style="display:flex;align-items:center;justify-content:center;"><span class="meta">${t("no_photo_yet")}</span></div>`;

  const loc = [p.city, p.district, p.neighborhood].filter(Boolean).join(" / ") || "-";
  const chips = [];
  chips.push(`<span class="spec-chip">${ltLabel(p.listing_type)} • ${esc(p.property_type || "Daire")}</span>`);
  if (p.rooms) chips.push(`<span class="spec-chip">🛏 ${esc(p.rooms)}</span>`);
  if (p.gross_sqm) chips.push(`<span class="spec-chip">📐 ${t("gross")}: ${p.gross_sqm} m²</span>`);
  if (p.net_sqm) chips.push(`<span class="spec-chip">📐 ${t("net")}: ${p.net_sqm} m²</span>`);
  if (!p.gross_sqm && !p.net_sqm && p.area_sqm) chips.push(`<span class="spec-chip">📐 ${p.area_sqm} m²</span>`);
  if (p.floor) chips.push(`<span class="spec-chip">🏢 ${esc(p.floor)}</span>`);
  if (p.building_age) chips.push(`<span class="spec-chip">🏗 ${t("lbl_age")}: ${esc(p.building_age)}</span>`);
  if (p.heating) chips.push(`<span class="spec-chip">🔥 ${esc(p.heating)}</span>`);
  if (Number(p.dues || 0) > 0) chips.push(`<span class="spec-chip">💳 ${t("lbl_dues")}: ${Number(p.dues).toLocaleString("tr-TR")} TL</span>`);
  if (p.ada_no || p.parsel_no) chips.push(`<span class="spec-chip">🗺 ${t("lbl_ada_parsel")}: ${esc(p.ada_no || "-")}/${esc(p.parsel_no || "-")}</span>`);
  if (p.zoning_status) chips.push(`<span class="spec-chip">📜 ${t("lbl_zoning")}: ${esc(p.zoning_status)}</span>`);
  if (p.builder_name) chips.push(`<span class="spec-chip">🏢 ${esc(p.builder_name)}</span>`);
  const propHookHtml = renderHookChips(p.hooks, "");
  const propMktHtml = clientMode ? "" : renderMarketEvalBadge(p.market_eval);
  const propPriceHistHtml = clientMode ? "" : renderPriceChangeBadge(p.price_change, p.price_date);

  const featItems = String(p.features || "").split(",").map(s => s.trim()).filter(Boolean);
  const featHtml = featItems.length
    ? `<div class="meta" style="margin-top:2px;font-weight:600;color:#e5c67e;">${t("lbl_features")}</div><div class="spec-chips">${featItems.map(f => `<span class="feat-chip">${esc(f)}</span>`).join("")}</div>`
    : "";
  const descHtml = p.description
    ? `<div class="prop-desc"><b>${t("lbl_desc")}:</b> ${esc(p.description)}</div>`
    : "";

  let topBadges = `<span class="status-tag">${esc(p.code)} • ${esc((p.status || "").toUpperCase())}</span>`;
  let adminBlock = "";
  if (clientMode) {
    topBadges = `<span class="status-tag">${esc(p.code)} • ${p.listing_type === "kiralik" ? t("rent_lbl") : t("sale_lbl")}</span>`;
    adminBlock = `<div class="meta" style="margin-top:auto;padding-top:8px;border-top:1px solid #263144;color:#e5c67e;font-weight:600;">${t("footer_agency_present")}</div>`;
  } else {
    const ownBits = [p.owner_name, p.owner_phone].filter(Boolean).join(" - ");
    const ownLine = ownBits ? `<div class="meta">${t("lbl_owner_short")}: ${esc(ownBits)}</div>` : "";
    const mapBtn = (p.lat && p.lng)
      ? `<button class="nav-btn" type="button" style="color:#86efac;border-color:#22c55e;background:#132a1e;margin-top:4px;width:100%;" onclick="openExternal('https://maps.google.com/?q=${Number(p.lat)},${Number(p.lng)}')">${t("open_map")}</button>`
      : "";
    adminBlock = `
      ${ownLine}
      ${mapBtn}
      <div class="form-row" style="margin-top:auto;padding-top:8px;">
        <button class="present-badge" type="button" onclick="toggleClientMode(true, ${p.id})">${t("btn_present_this")}</button>
        <button class="act recall" type="button" onclick="openListingDetail(${p.id})">${t("btn_edit_share")}</button>
      </div>`;
  }

  st.innerHTML = `
    <div class="card prop-card" id="active-prop-card">
      ${imgHtml}
      <div class="card-body">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;flex-wrap:wrap;">
          ${topBadges}
        </div>
        <div class="price">${p.price ? Number(p.price).toLocaleString("tr-TR") + " " + esc(p.currency || "TL") : t("no_price")}</div>
        ${propPriceHistHtml}
        <div class="title">${esc(p.title)}</div>
        <div class="meta">📍 ${esc(loc)}</div>
        <div class="spec-chips">${chips.join("")}</div>
        ${propHookHtml}
        ${propMktHtml}
        ${featHtml}
        ${descHtml}
        ${adminBlock}
      </div>
    </div>`;
  const el = document.getElementById("active-prop-card");
  let sx = 0;
  el.addEventListener("touchstart", e => { sx = e.touches[0].clientX; });
  el.addEventListener("touchend", e => {
    const dx = e.changedTouches[0].clientX - sx;
    if (Math.abs(dx) > 60) moveCard(dx < 0 ? 1 : -1);
  });
}

async function openListingDetail(propId) {
  document.getElementById("nav-row").classList.add("hidden");
  const st = document.getElementById("stage");
  st.innerHTML = `<div class="empty">${t("detail_loading")}</div>`;
  const resp = await fetch(`/api/listings/${propId}?uid=${encodeURIComponent(uid)}`, { headers: apiHeaders() });
  const data = await resp.json();
  if (!data.ok) { st.innerHTML = `<div class="empty">${t("detail_err")}</div>`; return; }
  const p = data.item;
  detailPhotos = (p.media || []).filter(m => m.media_type === "photo");
  const gallery = detailPhotos.map((m, i) => `
    <div class="photo-thumb-card ${m.is_cover ? "is-cover" : ""}">
      <img src="${m.public_url}" onclick="openDetailLightbox(${i})" alt="" />
      <div class="photo-thumb-acts">
        ${m.is_cover
          ? `<span class="meta" style="font-size:10px;color:#e5c67e;font-weight:700;">${t("lbl_cover_badge")}</span>`
          : `<button type="button" class="tiny-btn cover" onclick="setDetailPhotoCover(${p.id}, ${m.id})">⭐</button>`}
        <button type="button" class="tiny-btn del" onclick="deleteDetailPhoto(${p.id}, ${m.id})">✕</button>
      </div>
    </div>`
  ).join("") || `<span class="meta">${t("no_photo_yet")}</span>`;
  const pubHist = (p.publish_history || []).slice(0, 4).map(h =>
    `<div>• ${h.platform}: <b>${h.status}</b> ${h.error_msg ? '(' + h.error_msg.slice(0,40) + ')' : ''}</div>`
  ).join("");
  const cfg = p.configured_platforms || { instagram: true, facebook: true, whatsapp: false, tiktok: false };
  const platPill = (val, label, enabled) => enabled
    ? `<label class="chk-pill"><input type="checkbox" class="pub-chk" value="${val}" checked /> ${label}</label>`
    : `<label class="chk-pill" style="opacity:0.45;"><input type="checkbox" class="pub-chk" value="${val}" disabled /> ${label} (${t("lbl_not_configured")})</label>`;
  const ptOpts = ["Daire", "Villa", "Müstakil Ev", "Dükkan & Mağaza", "İş Yeri", "Arsa", "Tarla", "Bağ & Bahçe"]
    .map(opt => `<option value="${opt}" ${(p.property_type || "Daire") === opt ? "selected" : ""}>${opt}</option>`).join("");
  const ltOpts = [
    ["satilik", t("sale_lbl")],
    ["kiralik", t("rent_lbl")],
    ["devren_satilik", t("devren_sale_lbl")],
    ["devren_kiralik", t("devren_rent_lbl")],
    ["kat_karsiligi", t("kat_karsiligi_lbl")],
  ].map(([v, lbl]) => `<option value="${v}" ${(p.listing_type || "satilik") === v ? "selected" : ""}>${lbl}</option>`).join("");
  st.innerHTML = `
    <div class="card">
      <div class="card-body">
        <div style="display:flex;justify-content:space-between;align-items:center;">
          <span class="prop-code">${p.code} • ${p.status.toUpperCase()}</span>
          <button class="nav-btn" onclick="loadListings()">${t("back_list")}</button>
        </div>
        <div class="photo-strip">${gallery}</div>
        <div class="form-grid">
          <div class="form-row">
            <select id="ed-lt">${ltOpts}</select>
            <select id="ed-pt" onchange="togglePropTypeFields('ed')">${ptOpts}</select>
          </div>
          <input id="ed-title" value="${(p.title || '').replace(/"/g,'&quot;')}" placeholder="${t("ph_title")}" />
          <div class="form-row">
            <input id="ed-price" type="number" value="${p.price || 0}" placeholder="${t("ph_price")}" />
            <select id="ed-status">
              <option value="aktif" ${p.status==='aktif'?'selected':''}>${t("st_active")}</option>
              <option value="pasif" ${p.status==='pasif'?'selected':''}>${t("st_passive")}</option>
              <option value="satildi" ${p.status==='satildi'?'selected':''}>${t("st_sold")}</option>
            </select>
          </div>
          <div class="form-row ed-bldg-only">
            <input id="ed-rooms" value="${(p.rooms || '').replace(/"/g,'&quot;')}" placeholder="${t("ph_rooms_ex")}" />
            <input id="ed-gross" type="number" value="${p.gross_sqm || p.area_sqm || 0}" placeholder="${t("ph_gross")}" />
            <input id="ed-net" type="number" value="${p.net_sqm || 0}" placeholder="${t("ph_net")}" />
          </div>
          <div class="form-row ed-bldg-only">
            <input id="ed-floor" value="${(p.floor || '').replace(/"/g,'&quot;')}" placeholder="${t("ph_floor")}" />
            <input id="ed-dues" type="number" value="${p.dues || 0}" placeholder="${t("ph_dues")}" />
          </div>
          <div class="form-row ed-bldg-only">
            <input id="ed-age" value="${(p.building_age || '').replace(/"/g,'&quot;')}" placeholder="${t("ph_age")}" />
            <input id="ed-heating" value="${(p.heating || '').replace(/"/g,'&quot;')}" placeholder="${t("ph_heating")}" />
          </div>
          <input id="ed-builder" class="ed-bldg-only" value="${(p.builder_name || '').replace(/"/g,'&quot;')}" placeholder="${t("ph_builder")}" />
          <div class="form-row ed-land-only hidden">
            <input id="ed-area-land" type="number" value="${p.area_sqm || p.gross_sqm || 0}" placeholder="${t("ph_area_land")}" />
            <input id="ed-ada" value="${(p.ada_no || '').replace(/"/g,'&quot;')}" placeholder="${t("ph_ada")}" />
            <input id="ed-parsel" value="${(p.parsel_no || '').replace(/"/g,'&quot;')}" placeholder="${t("ph_parsel")}" />
          </div>
          <input id="ed-zoning" class="ed-land-only hidden" value="${(p.zoning_status || '').replace(/"/g,'&quot;')}" placeholder="${t("ph_zoning")}" />
          <div class="form-row">
            <input id="ed-nb" value="${(p.neighborhood || '').replace(/"/g,'&quot;')}" placeholder="${t("ph_nb")}" />
            <input id="ed-eids" value="${(p.eids_code || '').replace(/"/g,'&quot;')}" placeholder="${t("ph_eids")}" />
          </div>
          <button class="act contacted" onclick="saveListingEdit(${p.id})">${t("btn_save")}</button>
          <div class="form-row">
            <label class="act agency" style="text-align:center;cursor:pointer;">
              ${t("btn_cam_photo")}
              <input type="file" accept="image/*" capture="environment" class="sr-file" onchange="uploadListingPhotos(${p.id}, this)" />
            </label>
            <label class="act agency" style="text-align:center;cursor:pointer;">
              ${t("btn_gal_photo")}
              <input type="file" accept="image/*" multiple class="sr-file" onchange="uploadListingPhotos(${p.id}, this)" />
            </label>
          </div>
          <div class="form-row">
            <button class="act recall" onclick="generateStudio(${p.id}, 'story')">${t("btn_story")}</button>
            <button class="act recall" onclick="generateStudio(${p.id}, 'post')">${t("btn_post")}</button>
          </div>
          <div class="meta" style="margin-top:2px;font-weight:700;color:#e5c67e;">${t("lbl_copy_text")}</div>
          <div class="form-row">
            <button class="nav-btn" type="button" onclick="copySocialText(${p.id}, 'tr')">🇹🇷 TR</button>
            <button class="nav-btn" type="button" onclick="copySocialText(${p.id}, 'de')">🇩🇪 DE</button>
            <button class="nav-btn" type="button" onclick="copySocialText(${p.id}, 'en')">🇬🇧 EN</button>
          </div>
          <div class="meta" style="margin-top:2px;font-weight:700;color:#e5c67e;">${t("social_head")}</div>
          <div class="chk-grid">
            ${platPill("instagram", "Instagram", cfg.instagram)}
            ${platPill("facebook", "Facebook", cfg.facebook)}
            ${platPill("whatsapp", t("wa_chan"), cfg.whatsapp)}
            ${platPill("tiktok", "TikTok", cfg.tiktok)}
          </div>
          <button class="act contacted" onclick="queuePublish(${p.id})">${t("btn_queue_pub")}</button>
          <button class="skip-mini-btn" style="justify-content:center;width:100%;" type="button" onclick="deleteListingAction(${p.id})">${p.is_admin ? t("btn_del_prop") : t("btn_del_prop_req")}</button>
          <div id="pub-status" class="meta">${pubHist}</div>
        </div>
      </div>
    </div>`;
  togglePropTypeFields("ed");
}

async function copySocialText(propId, langCode) {
  const resp = await fetch(`/api/listings/${propId}/texts?uid=${encodeURIComponent(uid)}&lang=${encodeURIComponent(langCode)}`, { headers: apiHeaders() });
  const data = await resp.json().catch(() => ({}));
  const txt = data.pack && data.pack.instagram ? data.pack.instagram : "";
  if (!txt) return;
  try {
    await navigator.clipboard.writeText(txt);
    document.getElementById("pub-status").textContent = `${t("msg_copied")} (${langCode.toUpperCase()})`;
  } catch {
    document.getElementById("pub-status").innerHTML = `<textarea style="width:100%;height:90px;">${esc(txt)}</textarea>`;
  }
}

async function deleteListingAction(propId) {
  if (!confirm(t("confirm_del_prop"))) return;
  const resp = await fetch(`/api/listings/${propId}/delete`, {
    method: "POST",
    headers: apiHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ telegram_user_id: parseInt(uid, 10) || 0 })
  });
  const data = await resp.json().catch(() => ({}));
  if (data.ok && data.mode === "deleted") {
    loadListings();
  } else if (data.ok && data.mode === "requested") {
    document.getElementById("pub-status").textContent = t("msg_del_requested");
  }
}

function openDetailLightbox(startIdx = 0) {
  if (!detailPhotos.length) return;
  openLightbox(detailPhotos.map(m => m.public_url), detailPhotos.map(m => m.room_label || ""), startIdx);
}

async function setDetailPhotoCover(propId, mediaId) {
  const resp = await fetch(`/api/listings/${propId}/photos/${mediaId}/cover`, {
    method: "POST",
    headers: apiHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ telegram_user_id: parseInt(uid, 10) || 0 })
  });
  const data = await resp.json().catch(() => ({}));
  if (data.ok) openListingDetail(propId);
}

async function deleteDetailPhoto(propId, mediaId) {
  if (!confirm(t("confirm_del_photo"))) return;
  const resp = await fetch(`/api/listings/${propId}/photos/${mediaId}/delete`, {
    method: "POST",
    headers: apiHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ telegram_user_id: parseInt(uid, 10) || 0 })
  });
  const data = await resp.json().catch(() => ({}));
  if (data.ok) openListingDetail(propId);
}

async function saveListingEdit(propId) {
  const pt = document.getElementById("ed-pt").value;
  const isLand = LAND_PROP_TYPES.has(pt);
  const payload = {
    telegram_user_id: parseInt(uid, 10) || 0,
    listing_type: document.getElementById("ed-lt").value,
    property_type: pt,
    title: document.getElementById("ed-title").value.trim(),
    price: parseInt(document.getElementById("ed-price").value || "0", 10),
    status: document.getElementById("ed-status").value,
    neighborhood: document.getElementById("ed-nb").value.trim(),
    eids_code: document.getElementById("ed-eids").value.trim(),
    rooms: isLand ? "" : document.getElementById("ed-rooms").value.trim(),
    area_sqm: isLand ? parseInt(document.getElementById("ed-area-land").value || "0", 10) : 0,
    gross_sqm: isLand ? 0 : parseInt(document.getElementById("ed-gross").value || "0", 10),
    net_sqm: isLand ? 0 : parseInt(document.getElementById("ed-net").value || "0", 10),
    floor: isLand ? "" : document.getElementById("ed-floor").value.trim(),
    dues: isLand ? 0 : parseInt(document.getElementById("ed-dues").value || "0", 10),
    building_age: isLand ? "" : document.getElementById("ed-age").value.trim(),
    heating: isLand ? "" : document.getElementById("ed-heating").value.trim(),
    builder_name: isLand ? "" : (document.getElementById("ed-builder") ? document.getElementById("ed-builder").value.trim() : ""),
    ada_no: isLand ? document.getElementById("ed-ada").value.trim() : "",
    parsel_no: isLand ? document.getElementById("ed-parsel").value.trim() : "",
    zoning_status: isLand ? document.getElementById("ed-zoning").value.trim() : "",
  };
  const resp = await fetch(`/api/listings/${propId}`, {
    method: "PATCH", headers: apiHeaders({ "Content-Type": "application/json" }), body: JSON.stringify(payload)
  });
  const data = await resp.json();
  document.getElementById("pub-status").innerHTML = data.ok ? t("msg_updated") : t("msg_update_err");
}

function readFileAsDataUrl(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || ""));
    reader.onerror = () => reject(new Error("read_error"));
    reader.readAsDataURL(file);
  });
}

async function preparePhotoBase64(file, maxDim = 1600, quality = 0.84) {
  let bmp = null;
  let objUrl = "";
  try {
    let src = null;
    let w = 0;
    let h = 0;
    if (typeof createImageBitmap === "function") {
      bmp = await createImageBitmap(file);
      src = bmp;
      w = bmp.width;
      h = bmp.height;
    } else {
      objUrl = URL.createObjectURL(file);
      const img = await new Promise((res, rej) => {
        const i = new Image();
        i.onload = () => res(i);
        i.onerror = rej;
        i.src = objUrl;
      });
      src = img;
      w = img.naturalWidth || img.width;
      h = img.naturalHeight || img.height;
    }
    if (!w || !h) return await readFileAsDataUrl(file);
    const scale = Math.min(1, maxDim / Math.max(w, h));
    const cw = Math.max(1, Math.round(w * scale));
    const ch = Math.max(1, Math.round(h * scale));
    const canvas = document.createElement("canvas");
    canvas.width = cw;
    canvas.height = ch;
    const ctx = canvas.getContext("2d");
    if (!ctx) return await readFileAsDataUrl(file);
    ctx.fillStyle = "#ffffff";
    ctx.fillRect(0, 0, cw, ch);
    ctx.drawImage(src, 0, 0, cw, ch);
    const out = canvas.toDataURL("image/jpeg", quality);
    if (out && out.startsWith("data:image/")) return out;
  } catch (e) {
    // Fallback to raw DataURL if canvas decode fails
  } finally {
    if (bmp && typeof bmp.close === "function") bmp.close();
    if (objUrl) URL.revokeObjectURL(objUrl);
  }
  return await readFileAsDataUrl(file);
}

async function uploadListingPhotos(propId, input) {
  const files = Array.from((input && input.files) || []);
  if (!files.length) return;
  const statusEl = document.getElementById("pub-status");
  let okCount = 0;
  let lastErr = "";
  for (let i = 0; i < files.length; i++) {
    if (statusEl) {
      statusEl.textContent = files.length > 1
        ? `${t("msg_uploading")} (${i + 1}/${files.length})`
        : t("msg_uploading");
    }
    try {
      const b64 = await preparePhotoBase64(files[i]);
      const resp = await fetch(`/api/listings/${propId}/photos`, {
        method: "POST",
        headers: apiHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({ telegram_user_id: parseInt(uid, 10) || 0, data_base64: b64 })
      });
      const data = await resp.json().catch(() => ({}));
      if (resp.ok && data.ok) {
        okCount++;
      } else {
        lastErr = data.error || `HTTP ${resp.status}`;
      }
    } catch (err) {
      lastErr = String(err || "upload_err");
    }
  }
  if (input) input.value = "";
  if (okCount > 0) {
    await openListingDetail(propId);
    const stAfter = document.getElementById("pub-status");
    if (stAfter) {
      stAfter.textContent = lastErr
        ? `✅ ${okCount}/${files.length} ${t("msg_upload_ok_n")} (⚠️ ${lastErr})`
        : `✅ ${okCount} ${t("msg_upload_ok_n")}`;
    }
  } else if (statusEl) {
    statusEl.textContent = `${t("msg_upload_err")}${lastErr ? " (" + lastErr + ")" : ""}`;
  }
}

function clearStagedNewPhotos() {
  stagedNewPhotos.forEach(item => {
    if (item && item.previewUrl) URL.revokeObjectURL(item.previewUrl);
  });
  stagedNewPhotos = [];
}

function addStagedNewPhotos(input) {
  const files = Array.from((input && input.files) || []);
  for (const f of files) {
    stagedNewPhotos.push({ file: f, previewUrl: URL.createObjectURL(f) });
  }
  if (input) input.value = "";
  renderStagedNewPhotos();
}

function removeStagedNewPhoto(rmIdx) {
  const removed = stagedNewPhotos.splice(rmIdx, 1);
  if (removed[0] && removed[0].previewUrl) URL.revokeObjectURL(removed[0].previewUrl);
  renderStagedNewPhotos();
}

function renderStagedNewPhotos() {
  const box = document.getElementById("nw-photo-strip");
  if (!box) return;
  if (!stagedNewPhotos.length) {
    box.innerHTML = `<span class="meta">${t("no_photo_yet")}</span>`;
    return;
  }
  box.innerHTML = stagedNewPhotos.map((item, i) => `
    <div class="photo-thumb-card ${i === 0 ? "is-cover" : ""}">
      <img src="${item.previewUrl}" alt="" />
      <div class="photo-thumb-acts">
        <span class="meta" style="font-size:10px;color:#e5c67e;">${i === 0 ? t("lbl_cover_badge") : "#" + (i + 1)}</span>
        <button type="button" class="tiny-btn del" onclick="removeStagedNewPhoto(${i})">✕</button>
      </div>
    </div>
  `).join("");
}

async function generateStudio(propId, format) {
  document.getElementById("pub-status").textContent = t("msg_studio_gen");
  const resp = await fetch(`/api/listings/${propId}/studio`, {
    method: "POST", headers: apiHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ telegram_user_id: parseInt(uid, 10) || 0, format, theme: "editorial_dark" })
  });
  const data = await resp.json();
  document.getElementById("pub-status").innerHTML = data.ok ? `✅ ${data.message}` : `❌ ${data.error || t("msg_studio_err")}`;
}

async function queuePublish(propId) {
  const plats = Array.from(document.querySelectorAll(".pub-chk:checked")).map(c => c.value);
  if (!plats.length) return;
  const resp = await fetch(`/api/listings/${propId}/publish`, {
    method: "POST", headers: apiHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ telegram_user_id: parseInt(uid, 10) || 0, platforms: plats })
  });
  const data = await resp.json();
  document.getElementById("pub-status").innerHTML = data.ok
    ? `✅ <b>${(data.queued || []).length} ${t("msg_platform")}</b> ${t("msg_queued")}` : t("msg_queue_err");
}

function openNewListing() {
  clearStagedNewPhotos();
  document.getElementById("nav-row").classList.add("hidden");
  document.getElementById("stage").innerHTML = `
    <div class="card"><div class="card-body">
      <div style="display:flex;justify-content:space-between;align-items:center;">
        <span class="prop-code">${t("new_prop_head")}</span>
        <button class="nav-btn" onclick="clearStagedNewPhotos();loadListings()">${t("btn_cancel")}</button>
      </div>
      <div class="form-grid">
        <div class="form-row">
          <select id="nw-lt">
            <option value="satilik">${t("sale_lbl")}</option>
            <option value="kiralik">${t("rent_lbl")}</option>
            <option value="devren_satilik">${t("devren_sale_lbl")}</option>
            <option value="devren_kiralik">${t("devren_rent_lbl")}</option>
            <option value="kat_karsiligi">${t("kat_karsiligi_lbl")}</option>
          </select>
          <select id="nw-pt" onchange="togglePropTypeFields('nw')">
            <option value="Daire">Daire</option>
            <option value="Villa">Villa</option>
            <option value="Müstakil Ev">Müstakil Ev</option>
            <option value="Dükkan & Mağaza">Dükkan & Mağaza</option>
            <option value="İş Yeri">İş Yeri</option>
            <option value="Arsa">Arsa</option>
            <option value="Tarla">Tarla</option>
            <option value="Bağ & Bahçe">Bağ & Bahçe</option>
          </select>
        </div>
        <input id="nw-title" placeholder="${t("ph_title_req")}" />
        <div class="form-row">
          <input id="nw-dist" value="Merkez" placeholder="${t("ph_dist")}" />
          <input id="nw-nb" placeholder="${t("ph_nb_ex")}" />
        </div>
        <div class="form-row">
          <input id="nw-price" type="number" placeholder="${t("ph_price_tl")}" />
          <input id="nw-eids" placeholder="${t("ph_eids")}" />
        </div>
        <div class="form-row nw-bldg-only">
          <input id="nw-rooms" placeholder="${t("ph_rooms_ex")}" />
          <input id="nw-gross" type="number" placeholder="${t("ph_gross")}" />
          <input id="nw-net" type="number" placeholder="${t("ph_net")}" />
        </div>
        <div class="form-row nw-bldg-only">
          <input id="nw-floor" placeholder="${t("ph_floor")}" />
          <input id="nw-dues" type="number" placeholder="${t("ph_dues")}" />
        </div>
        <div class="form-row nw-bldg-only">
          <input id="nw-age" placeholder="${t("ph_age")}" />
          <input id="nw-heating" placeholder="${t("ph_heating")}" />
        </div>
        <input id="nw-builder" class="nw-bldg-only" placeholder="${t("ph_builder")}" />
        <div class="form-row nw-land-only hidden">
          <input id="nw-area-land" type="number" placeholder="${t("ph_area_land")}" />
          <input id="nw-ada" placeholder="${t("ph_ada")}" />
          <input id="nw-parsel" placeholder="${t("ph_parsel")}" />
        </div>
        <input id="nw-zoning" class="nw-land-only hidden" placeholder="${t("ph_zoning")}" />
        <input id="nw-features" placeholder="${t("ph_features")}" />
        <textarea id="nw-desc" rows="2" placeholder="${t("ph_desc")}"></textarea>
        <div class="form-row">
          <input id="nw-owner-name" placeholder="${t("ph_owner_name")}" />
          <input id="nw-owner-phone" placeholder="${t("ph_owner_phone")}" />
        </div>
        <div class="meta" style="font-weight:700;color:#e5c67e;">${t("lbl_staged_photos")}</div>
        <div class="form-row">
          <label class="act agency" style="text-align:center;cursor:pointer;">
            ${t("btn_cam_photo")}
            <input type="file" accept="image/*" capture="environment" class="sr-file" onchange="addStagedNewPhotos(this)" />
          </label>
          <label class="act agency" style="text-align:center;cursor:pointer;">
            ${t("btn_gal_photo")}
            <input type="file" accept="image/*" multiple class="sr-file" onchange="addStagedNewPhotos(this)" />
          </label>
        </div>
        <div id="nw-photo-strip" class="photo-strip"><span class="meta">${t("no_photo_yet")}</span></div>
        <button id="nw-save-btn" class="act contacted" onclick="createListing()">${t("btn_create_prop")}</button>
        <div id="nw-msg" class="meta"></div>
      </div>
    </div></div>`;
  togglePropTypeFields("nw");
}

async function createListing() {
  const pt = document.getElementById("nw-pt").value;
  const isLand = LAND_PROP_TYPES.has(pt);
  const payload = {
    telegram_user_id: parseInt(uid, 10) || 0,
    listing_type: document.getElementById("nw-lt").value,
    property_type: pt,
    title: document.getElementById("nw-title").value.trim(),
    district: document.getElementById("nw-dist").value.trim(),
    neighborhood: document.getElementById("nw-nb").value.trim(),
    rooms: isLand ? "" : document.getElementById("nw-rooms").value.trim(),
    area_sqm: isLand ? parseInt(document.getElementById("nw-area-land").value || "0", 10) : 0,
    gross_sqm: isLand ? 0 : parseInt(document.getElementById("nw-gross").value || "0", 10),
    net_sqm: isLand ? 0 : parseInt(document.getElementById("nw-net").value || "0", 10),
    floor: isLand ? "" : document.getElementById("nw-floor").value.trim(),
    dues: isLand ? 0 : parseInt(document.getElementById("nw-dues").value || "0", 10),
    building_age: isLand ? "" : document.getElementById("nw-age").value.trim(),
    heating: isLand ? "" : document.getElementById("nw-heating").value.trim(),
    builder_name: isLand ? "" : (document.getElementById("nw-builder") ? document.getElementById("nw-builder").value.trim() : ""),
    ada_no: isLand ? document.getElementById("nw-ada").value.trim() : "",
    parsel_no: isLand ? document.getElementById("nw-parsel").value.trim() : "",
    zoning_status: isLand ? document.getElementById("nw-zoning").value.trim() : "",
    price: parseInt(document.getElementById("nw-price").value || "0", 10),
    eids_code: document.getElementById("nw-eids").value.trim(),
    features: document.getElementById("nw-features").value.trim(),
    description: document.getElementById("nw-desc").value.trim(),
    owner_name: document.getElementById("nw-owner-name").value.trim(),
    owner_phone: document.getElementById("nw-owner-phone").value.trim(),
  };
  const msgEl = document.getElementById("nw-msg");
  const saveBtn = document.getElementById("nw-save-btn");
  if (!payload.title) { msgEl.textContent = t("warn_title"); return; }
  if (saveBtn) saveBtn.disabled = true;
  try {
    const resp = await fetch("/api/listings", {
      method: "POST", headers: apiHeaders({ "Content-Type": "application/json" }), body: JSON.stringify(payload)
    });
    const data = await resp.json();
    if (!(data.ok && data.item)) {
      msgEl.textContent = t("err_save");
      return;
    }
    const propId = data.item.id;
    let uploaded = 0;
    let lastErr = "";
    for (let i = 0; i < stagedNewPhotos.length; i++) {
      msgEl.textContent = `${t("msg_uploading")} (${i + 1}/${stagedNewPhotos.length})`;
      try {
        const b64 = await preparePhotoBase64(stagedNewPhotos[i].file);
        const uResp = await fetch(`/api/listings/${propId}/photos`, {
          method: "POST",
          headers: apiHeaders({ "Content-Type": "application/json" }),
          body: JSON.stringify({ telegram_user_id: parseInt(uid, 10) || 0, data_base64: b64 })
        });
        const uData = await uResp.json().catch(() => ({}));
        if (uResp.ok && uData.ok) uploaded++;
        else lastErr = uData.error || `HTTP ${uResp.status}`;
      } catch (err) {
        lastErr = String(err || "upload_err");
      }
    }
    const hadPhotos = stagedNewPhotos.length;
    clearStagedNewPhotos();
    await openListingDetail(propId);
    if (hadPhotos > 0) {
      const stAfter = document.getElementById("pub-status");
      if (stAfter) {
        stAfter.textContent = lastErr
          ? `✅ ${uploaded}/${hadPhotos} ${t("msg_upload_ok_n")} (⚠️ ${lastErr})`
          : `✅ ${uploaded} ${t("msg_upload_ok_n")}`;
      }
    }
  } finally {
    if (saveBtn) saveBtn.disabled = false;
  }
}

