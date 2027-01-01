function setFsboSub(sub, btn) {
  fsboSub = sub;
  document.querySelectorAll("#fsbo-sub-row .tab-btn").forEach(b => b.classList.remove("active"));
  if (btn) btn.classList.add("active");
  document.getElementById("note-wrap").classList.toggle("hidden", sub === "agency");
  document.getElementById("nb-select").value = "";
  updateBarForTab();
  loadCards();
}

function openExploreMode() {
  const btn = document.getElementById("btn-sub-explore");
  setFsboSub("explore", btn);
}

function setFocus(f, btn) {
  currentFocus = f;
  document.querySelectorAll("#fsbo-focus-row .focus-btn").forEach(b => b.classList.remove("active"));
  if (btn) btn.classList.add("active");
  loadCards();
}

function updateBarForTab() {
  const bar = document.getElementById("action-bar");
  if (fsboSub === "agency") {
    bar.innerHTML = `<button class="act contacted" style="grid-column: span 3;" onclick="act('restore_fsbo', 0)">${t("act_restore")}</button>`;
  } else {
    bar.innerHTML = `
      <button class="act contacted" onclick="act('contacted', 15)">${t("act_contacted")}</button>
      <button class="act unreachable" onclick="act('unreachable', 1)">${t("act_unreachable")}</button>
      <button class="act recall" onclick="act('recall_3d', 3)">${t("act_3d")}</button>
      <button class="act recall" onclick="act('recall_7d', 7)">${t("act_7d")}</button>
      <button class="act recall" onclick="act('recall_expire', 25)">${t("act_expire")}</button>
      <button class="act agency" onclick="act('agency', 0)">${t("act_agency")}</button>`;
  }
}

let fsboAbortCtrl = null;

function resetFsboFilters() {
  document.getElementById("nb-select").value = "";
  document.getElementById("fsbo-pt-filter").value = "";
  document.getElementById("rooms-filter").value = "";
  document.getElementById("min-price").value = "";
  document.getElementById("max-price").value = "";
  if (document.getElementById("fsbo-sqm-mode")) document.getElementById("fsbo-sqm-mode").value = "net";
  if (document.getElementById("fsbo-min-sqm")) document.getElementById("fsbo-min-sqm").value = "";
  if (document.getElementById("fsbo-max-sqm")) document.getElementById("fsbo-max-sqm").value = "";
  document.getElementById("fsbo-q").value = "";
  currentFocus = "all";
  document.querySelectorAll("#fsbo-focus-row .focus-btn").forEach((b, i) => b.classList.toggle("active", i === 0));
  loadCards();
}


function buildFsboQuery(offset = 0) {
  const nb = document.getElementById("nb-select").value;
  const pt = document.getElementById("fsbo-pt-filter").value;
  const rooms = document.getElementById("rooms-filter").value;
  const minP = document.getElementById("min-price").value.trim();
  const maxP = document.getElementById("max-price").value.trim();
  const sqmMode = document.getElementById("fsbo-sqm-mode") ? document.getElementById("fsbo-sqm-mode").value : "net";
  const minSqm = document.getElementById("fsbo-min-sqm") ? document.getElementById("fsbo-min-sqm").value.trim() : "";
  const maxSqm = document.getElementById("fsbo-max-sqm") ? document.getElementById("fsbo-max-sqm").value.trim() : "";
  const q = document.getElementById("fsbo-q").value.trim();
  const qs = new URLSearchParams({
    uid,
    nb,
    property_type: pt,
    q,
    tab: fsboSub,
    focus: currentFocus,
    rooms,
    min_price: minP,
    max_price: maxP,
    sqm_mode: sqmMode,
    min_sqm: minSqm,
    max_sqm: maxSqm,
    limit: String(BATCH_SIZE),
    offset: String(Math.max(0, offset)),
  });
  return { qs, nb };
}

function placeBatchIntoDeck(deck, items, reqOffset, serverTotal) {
  const targetLen = Math.max(Number(serverTotal || 0), reqOffset + items.length, deck.length);
  while (deck.length < targetLen) deck.push(null);
  if (serverTotal >= 0 && deck.length > serverTotal) {
    while (deck.length > serverTotal && deck[deck.length - 1] === null) deck.pop();
  }
  const byId = new Map();
  for (let i = 0; i < deck.length; i++) {
    if (deck[i] && deck[i].id != null) byId.set(deck[i].id, i);
  }
  items.forEach((it, j) => {
    const pos = reqOffset + j;
    while (deck.length <= pos) deck.push(null);
    const prev = byId.get(it.id);
    if (prev !== undefined && prev !== pos) {
      deck[prev] = null;
    }
    deck[pos] = it;
    byId.set(it.id, pos);
  });
  return deck.some(x => x === null);
}

function computeSliceOffset(deckLen, targetIdx, dir) {
  if (dir < 0) return Math.max(0, targetIdx - BATCH_SIZE + 1);
  return Math.max(0, Math.min(targetIdx, Math.max(0, deckLen - 1)));
}

function findMissingNear(deck, curIdx, dir) {
  const len = deck.length;
  if (!len) return null;
  const stepDir = dir < 0 ? -1 : 1;
  for (let s = 1; s <= PREFETCH_THRESHOLD; s++) {
    const cand = ((curIdx + s * stepDir) % len + len) % len;
    if (!deck[cand]) {
      return { targetIdx: cand, offset: computeSliceOffset(len, cand, stepDir) };
    }
  }
  return null;
}

function nearestLoadedIndex(deck, preferredIdx) {
  if (!deck.length) return 0;
  const clamped = Math.max(0, Math.min(preferredIdx, deck.length - 1));
  if (deck[clamped]) return clamped;
  for (let d = 1; d < deck.length; d++) {
    if (clamped - d >= 0 && deck[clamped - d]) return clamped - d;
    if (clamped + d < deck.length && deck[clamped + d]) return clamped + d;
  }
  return 0;
}

async function loadCards() {
  const gen = ++deckGen;
  isFetchingMore = false;
  fsboDir = 1;
  if (fsboAbortCtrl) {
    try { fsboAbortCtrl.abort(); } catch {}
  }
  fsboAbortCtrl = new AbortController();
  const { qs, nb } = buildFsboQuery(0);
  let resp;
  try {
    resp = await fetch(`/api/swipe-cards?${qs.toString()}`, {
      headers: apiHeaders(),
      signal: fsboAbortCtrl.signal,
    });
  } catch (err) {
    if (err && err.name === "AbortError") return;
    throw err;
  }
  const data = await resp.json();
  if (gen !== deckGen) return;
  if (data.lang && data.lang !== uiLang) {
    uiLang = data.lang;
    applyMiniAppLang();
  }
  const incoming = data.items || [];
  const srvTotal = Number(data.total ?? incoming.length);
  cards = new Array(Math.max(srvTotal, incoming.length)).fill(null);
  hasMore = placeBatchIntoDeck(cards, incoming, 0, srvTotal);
  totalMatching = cards.length;
  idx = 0;
  photoIdx = 0;
  const rb = document.getElementById("region-lock-banner");
  if (rb) {
    rb.classList.toggle("hidden", !data.restricted_to_own || fsboSub === "explore" || fsboSub === "agency" || clientMode);
  }
  const sel = document.getElementById("nb-select");
  if (!nb && data.neighborhoods) {
    sel.innerHTML = `<option value="">${t("nb_all_open")}</option>`;
    sel.options[0].dataset.populated = "1";
    data.neighborhoods.forEach(n => {
      const o = document.createElement("option");
      o.value = n; o.textContent = n; sel.appendChild(o);
    });
  }
  renderCard();
}

async function fetchFsboSlice(offset, targetIdx) {
  if (currentHub !== "fsbo") return false;
  if (fsboFetchPromise) {
    await fsboFetchPromise;
    if (targetIdx != null && cards[targetIdx]) return true;
  }
  isFetchingMore = true;
  const gen = deckGen;
  fsboFetchPromise = (async () => {
    try {
      const { qs } = buildFsboQuery(offset);
      const resp = await fetch(`/api/swipe-cards?${qs.toString()}`, {
        headers: apiHeaders()
      });
      const data = await resp.json();
      if (gen !== deckGen) return false;
      const incoming = data.items || [];
      const srvTotal = Number(data.total ?? cards.length);
      const actualOffset = Number(data.offset ?? offset);
      hasMore = placeBatchIntoDeck(cards, incoming, actualOffset, srvTotal);
      totalMatching = cards.length;
      return incoming.length > 0;
    } catch {
      return false;
    } finally {
      isFetchingMore = false;
      fsboFetchPromise = null;
    }
  })();
  return fsboFetchPromise;
}

function maybePrefetchMore(dir = fsboDir) {
  if (!hasMore || isFetchingMore || currentHub !== "fsbo") return;
  const miss = findMissingNear(cards, idx, dir);
  if (miss) {
    fetchFsboSlice(miss.offset, miss.targetIdx);
  }
}

function preloadNextPhoto() {
  if (cards.length <= 1 && !hasMore) return;
  const stepDir = fsboDir < 0 ? -1 : 1;
  const nextIdx = ((idx + stepDir) % cards.length + cards.length) % cards.length;
  const nextCard = cards[nextIdx];
  if (!nextCard || nextIdx === idx) return;
  const nextPhotos = (nextCard.photo_urls && nextCard.photo_urls.length)
    ? nextCard.photo_urls
    : (nextCard.photo_url ? [nextCard.photo_url] : []);
  if (nextPhotos[0]) {
    const pre = new Image();
    pre.src = nextPhotos[0];
  }
}

function updateCounter() {
  const ctr = document.getElementById("counter");
  if (currentHub === "listings" && listingsView === "cards") {
    if (!propCards.length) {
      ctr.textContent = "0 / 0";
      return;
    }
    const totalDisp = Math.max(propCards.length, propTotal);
    ctr.textContent = `${propIdx + 1} / ${totalDisp} • ${t("swipe_hint")}`;
    return;
  }
  if (!cards.length) {
    ctr.textContent = "0 / 0";
    return;
  }
  const totalDisp = Math.max(cards.length, totalMatching);
  ctr.textContent = `${idx + 1} / ${totalDisp} • ${t("swipe_hint")}`;
}

async function moveCard(delta) {
  const stepDir = delta < 0 ? -1 : 1;
  if (currentHub === "listings" && listingsView === "cards") {
    if (!propCards.length) return;
    propDir = stepDir;
    const targetIdx = ((propIdx + stepDir) % propCards.length + propCards.length) % propCards.length;
    if (!propCards[targetIdx]) {
      const offset = computeSliceOffset(propCards.length, targetIdx, stepDir);
      await fetchPropSlice(offset, targetIdx);
    }
    propIdx = propCards[targetIdx] ? targetIdx : nearestLoadedIndex(propCards, targetIdx);
    propPhotoIdx = 0;
    renderPropCard();
    return;
  }
  if (!cards.length) return;
  fsboDir = stepDir;
  const targetIdx = ((idx + stepDir) % cards.length + cards.length) % cards.length;
  if (!cards[targetIdx]) {
    const offset = computeSliceOffset(cards.length, targetIdx, stepDir);
    await fetchFsboSlice(offset, targetIdx);
  }
  idx = cards[targetIdx] ? targetIdx : nearestLoadedIndex(cards, targetIdx);
  photoIdx = 0;
  renderCard();
}

function shiftPhoto(delta, ev) {
  if (ev) ev.stopPropagation();
  if (currentHub === "listings" && listingsView === "cards") {
    const p = propCards[propIdx];
    const photos = (p && p.photo_urls && p.photo_urls.length) ? p.photo_urls : (p && p.cover_url ? [p.cover_url] : []);
    if (photos.length <= 1) return;
    propPhotoIdx = (propPhotoIdx + delta + photos.length) % photos.length;
    renderPropCard();
    return;
  }
  const c = cards[idx];
  const photos = (c && c.photo_urls && c.photo_urls.length) ? c.photo_urls : (c && c.photo_url ? [c.photo_url] : []);
  if (photos.length <= 1) return;
  photoIdx = (photoIdx + delta + photos.length) % photos.length;
  renderCard();
}

async function renderCard() {
  const st = document.getElementById("stage");
  if (!cards.length) {
    updateCounter();
    st.innerHTML = `<div class="empty">${t("empty_cards")}</div>`;
    return;
  }
  if (idx >= cards.length) idx = Math.max(0, cards.length - 1);
  if (!cards[idx]) {
    const offset = computeSliceOffset(cards.length, idx, fsboDir);
    await fetchFsboSlice(offset, idx);
    if (!cards.length) {
      updateCounter();
      st.innerHTML = `<div class="empty">${t("empty_cards")}</div>`;
      return;
    }
    if (!cards[idx]) idx = nearestLoadedIndex(cards, idx);
  }
  updateCounter();
  maybePrefetchMore(fsboDir);
  preloadNextPhoto();

  const c = cards[idx];
  if (!c) {
    st.innerHTML = `<div class="empty">${t("empty_cards")}</div>`;
    return;
  }
  const isRo = Boolean(c.read_only);
  const noteWrap = document.getElementById("note-wrap");
  const actBar = document.getElementById("action-bar");
  if (noteWrap) noteWrap.classList.toggle("hidden", clientMode || currentHub !== "fsbo" || fsboSub === "agency" || isRo);
  if (actBar) actBar.classList.toggle("hidden", clientMode || currentHub !== "fsbo" || isRo);

  const photos = (c.photo_urls && c.photo_urls.length) ? c.photo_urls : (c.photo_url ? [c.photo_url] : []);
  if (photoIdx >= photos.length) photoIdx = 0;
  const curPhoto = photos[photoIdx] || "";
  const imgHtml = curPhoto
    ? `<div class="img-wrap">
         <img class="card-img" src="${curPhoto}" onerror="this.parentElement.style.display='none'" />
         ${photos.length > 1 ? `<div class="img-nav"><button onclick="shiftPhoto(-1, event)">${t("prev_photo")}</button><span class="img-badge">📷 ${photoIdx + 1}/${photos.length}</span><button onclick="shiftPhoto(1, event)">${t("next_photo")}</button></div>` : ""}
       </div>`
    : "";
  let phoneHtml = "";
  if (isRo) {
    const ownerLine = c.territory_owner_name
      ? `<div class="meta" style="color:#fcd34d;font-weight:600;margin-top:4px;">👤 ${t("ro_owner_lbl")}: ${esc(c.territory_owner_name)}</div>`
      : "";
    const lockText = c.territory_reason === "own_unfinished" ? t("ro_own_unfinished") : t("ro_phone_locked");
    const refBtnLabel = c.territory_owner_name ? t("btn_refer_owner") : t("btn_refer_office");
    phoneHtml = `
      <div style="margin-top:6px;padding:9px 10px;border-radius:8px;background:rgba(245,158,11,0.10);border:1px solid rgba(245,158,11,0.42);">
        <div class="meta" style="color:#fde68a;">${lockText}</div>
        ${ownerLine}
        <button type="button" class="nav-btn" style="margin-top:7px;width:100%;color:#fef3c7;border-color:#d97706;background:#78350f;font-weight:600;" onclick="referTerritory(${Number(c.id)}, '${(c.territory_owner_name || "").replace(/'/g, "\\'")}')">${refBtnLabel}</button>
      </div>`;
  } else {
    phoneHtml = c.advertiser_phone && !c.advertiser_phone.includes("Gizli")
      ? `<a class="call-btn" href="tel:${c.advertiser_phone.replace(/[^\d+]/g,'')}">${t("call_now")} ${c.advertiser_phone}</a>`
      : `<div class="meta">${t("phone_lbl")} ${c.advertiser_phone || t("phone_missing")}</div>`;
  }
  const oppHtml = c.opportunity_score
    ? `<div class="meta" style="color:#e5c67e;font-weight:600;">${t("opp_prefix")} ${Math.round(c.opportunity_score * 100)}/100${c.opportunity_reasons && c.opportunity_reasons.length ? ' • ' + c.opportunity_reasons.join(', ') : ''})</div>`
    : "";
  const matchHtml = (c.matched_requests && c.matched_requests.length)
    ? `<div class="match-badge">🎯 <b>${c.matched_requests.length} ${t("match_head")}</b> (${t("match_flex")}): ${c.matched_requests.slice(0,2).map(m => `${m.client_name} (${m.max_price ? Number(m.max_price).toLocaleString('tr-TR') + ' TL' : '-'})`).join(', ')}</div>`
    : "";
  const m2Bits = [];
  if (c.gross_sqm) m2Bits.push(`${t("gross")}: ${c.gross_sqm} m²`);
  if (c.net_sqm) m2Bits.push(`${t("net")}: ${c.net_sqm} m²`);
  const m2Line = m2Bits.length ? `<div class="meta">📐 <b>${m2Bits.join(" • ")}</b></div>` : "";
  const landBits = [];
  if (c.zoning_status) landBits.push(`İmar: ${esc(c.zoning_status)}`);
  if (c.kaks_emsal) landBits.push(`Emsal: ${esc(c.kaks_emsal)}`);
  if (c.gabari) landBits.push(`Gabari: ${esc(c.gabari)}`);
  if (c.deed_status) landBits.push(`Tapu: ${esc(c.deed_status)}`);
  if (c.ada_no || c.parsel_no) landBits.push(`Ada/Parsel: ${esc(c.ada_no || "-")}/${esc(c.parsel_no || "-")}`);
  const landLine = landBits.length ? `<div class="meta" style="color:#a7f3d0;">🌿 ${landBits.join(" • ")}</div>` : "";
  const fsboHookHtml = renderHookChips(c.hooks, c.builder_name);
  const mktHtml = renderMarketEvalBadge(c.market_eval);
  const fsboPriceHistHtml = renderPriceChangeBadge(c.price_change, c.price_date);
  const statusTag = `<span class="status-tag">${t("status_prefix")} ${c.status_label || t("unreviewed_pill")}${c.next_call_at ? " • " + c.next_call_at : ""}</span>`;
  const roTag = isRo ? `<span class="off-tag" style="background:rgba(245,158,11,0.18);border-color:#f59e0b;color:#fde68a;">${t("ro_badge")}</span>` : "";
  const isOff = (c.seller_type || "").toLowerCase().includes("yayında değil");
  const offTag = isOff ? `<span class="off-tag">${t("off_market")}</span>` : "";
  const skipBtn = (fsboSub !== "agency" && !isRo)
    ? `<div style="display:flex;gap:5px;align-items:center;">
         <button type="button" class="skip-mini-btn" onclick="act('skip', 0)">${t("skip_neg")}</button>
         <button type="button" class="skip-mini-btn" style="background:rgba(127,29,29,0.55);border-color:#ef4444;color:#fecaca;" onclick="blacklistCurrentCard()">${t("btn_blacklist")}</button>
       </div>`
    : "";
  const multiPhoneHtml = (!isRo && Number(c.phone_listing_count || 0) >= 2)
    ? `<button type="button" class="match-badge" style="width:100%;text-align:left;cursor:pointer;background:rgba(245,158,11,0.14);border-color:#f59e0b;color:#fde68a;margin-top:4px;" onclick="openPhoneInContacts('${(c.phone_norm || "").replace(/'/g, "\\'")}')">🔗 <b>${t("multi_listing_lbl")} ${Number(c.phone_listing_count)} ${t("multi_listing_unit")}!</b>${Number(c.phone_prev_olumsuz || 0) > 0 ? ` (⚠️ ${Number(c.phone_prev_olumsuz)} önceki olumsuz)` : ""} — Tümünü Gör ▸</button>`
    : "";
  st.innerHTML = `
    <div class="card" id="active-card">
      ${imgHtml}
      <div class="card-body">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;flex-wrap:wrap;">
          <div style="display:flex;gap:5px;flex-wrap:wrap;align-items:center;">${statusTag}${roTag}${offTag}</div>
          ${skipBtn}
        </div>
        <div class="price">${c.price ? Number(c.price).toLocaleString("tr-TR") + " TL" : t("no_price")}</div>
        ${fsboPriceHistHtml}
        <div class="title">${c.title}</div>
        <div class="meta">📍 ${c.location_text || "-"} • ${c.specs_text || "-"}</div>
        ${m2Line}
        ${landLine}
        ${fsboHookHtml}
        ${mktHtml}
        <div class="meta">👤 ${c.advertiser_name || "-"} • 🗓 ${c.listing_date || "-"}</div>
        ${multiPhoneHtml}
        ${oppHtml}
        ${matchHtml}
        ${phoneHtml}
        ${c.lat && c.lng ? `<button class="nav-btn" type="button" style="color:#86efac;border-color:#22c55e;background:#132a1e;margin-top:4px;width:100%;" onclick="openExternal('https://maps.google.com/?q=${Number(c.lat)},${Number(c.lng)}')">${t("open_map")}</button>` : ""}
        ${c.url ? `<button class="nav-btn" type="button" style="color:#93c5fd;border-color:#2563eb;background:#1e293b;margin-top:4px;width:100%;" onclick="openExternal('${(c.url || "").replace(/'/g, "\\'")}')">${t("open_browser")}</button>` : ""}
      </div>
    </div>`;
  const el = document.getElementById("active-card");
  let sx = 0;
  el.addEventListener("touchstart", e => { sx = e.touches[0].clientX; });
  el.addEventListener("touchend", e => {
    const dx = e.changedTouches[0].clientX - sx;
    if (Math.abs(dx) > 60) moveCard(dx < 0 ? 1 : -1);
  });
}

async function referTerritory(fsboId, ownerName) {
  const note = window.prompt(t("refer_prompt"), "");
  if (note === null) return;
  try {
    const resp = await fetch("/api/territory-referral", {
      method: "POST",
      headers: apiHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({
        fsbo_id: fsboId,
        note: note.trim(),
        telegram_user_id: parseInt(uid, 10) || 0
      })
    });
    const data = await resp.json();
    if (resp.ok && data.ok) {
      const who = data.notified_name || ownerName || "";
      alert(`${t("refer_sent")} ${who}`);
    } else {
      alert(t("refer_err"));
    }
  } catch {
    alert(t("refer_err"));
  }
}

async function blacklistCurrentCard() {
  if (!cards.length) return;
  const c = cards[idx];
  if (!c || c.read_only) return;
  const reason = window.prompt(t("bl_prompt"), "");
  if (reason === null) return;
  const noteEl = document.getElementById("note-input");
  if (noteEl && reason.trim()) noteEl.value = reason.trim();
  await act("blacklist", 0);
}

function openPhoneInContacts(phoneNorm) {
  if (!phoneNorm) return;
  const btn = document.getElementById("tab-btn-contacts");
  document.getElementById("contacts-q").value = phoneNorm;
  document.getElementById("contacts-filter").value = "all";
  setHub("contacts", btn);
  setTimeout(() => openContactDetail(phoneNorm), 250);
}

async function act(action, days = 1) {
  if (!cards.length) return;
  const c = cards[idx];
  if (!c || c.read_only) return;
  const noteEl = document.getElementById("note-input");
  const note = noteEl ? noteEl.value.trim() : "";
  if (noteEl) noteEl.value = "";
  cards.splice(idx, 1);
  totalMatching = cards.length;
  hasMore = cards.some(x => x === null);
  if (idx >= cards.length) idx = Math.max(0, cards.length - 1);
  photoIdx = 0;
  renderCard();
  const resp = await fetch("/api/swipe-action", {
    method: "POST",
    headers: apiHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ id: c.id, source: c.source || "review", action, days, note, telegram_user_id: parseInt(uid, 10) || 0 })
  });
  if (resp.status === 403) {
    alert(t("ro_phone_locked"));
    await loadCards();
    return;
  }
  if (!cards.length && fsboSub === "cards") {
    document.getElementById("nb-select").value = "";
    await loadCards();
  }
}

