const DEFAULT_URL = "http://34.74.169.214:8787";

const DEFAULT_MERKEZ_SHORTCUTS = [
  { id: "m_all", label: "🏠 Merkez Tümü", url: "https://www.sahibinden.com/emlak/kutahya-merkez?pagingSize=50&sorting=date_desc" },
  { id: "m_sd", label: "🏢 Satılık Daire", url: "https://www.sahibinden.com/satilik-daire/kutahya-merkez?pagingSize=50&sorting=date_desc" },
  { id: "m_kd", label: "🔑 Kiralık", url: "https://www.sahibinden.com/kiralik-daire/kutahya-merkez?pagingSize=50&sorting=date_desc" },
  { id: "m_ar", label: "🌿 Arsa", url: "https://www.sahibinden.com/satilik-arsa/kutahya-merkez?pagingSize=50&sorting=date_desc" },
  { id: "m_tr", label: "🌾 Tarla", url: "https://www.sahibinden.com/satilik-tarla/kutahya-merkez?pagingSize=50&sorting=date_desc" },
  { id: "m_iy", label: "🏪 İş Yeri", url: "https://www.sahibinden.com/emlak-isyeri/kutahya-merkez?pagingSize=50&sorting=date_desc" },
];

const MONTHS_TR = {
  ocak: 0, subat: 1, "şubat": 1, mart: 2, nisan: 3, mayis: 4, "mayıs": 4,
  haziran: 5, temmuz: 6, agustos: 7, "ağustos": 7, eylul: 8, "eylül": 8,
  ekim: 9, kasim: 10, "kasım": 10, aralik: 11, "aralık": 11,
};

let allItems = [];
let maxDaysFilter = "all";
let onlyFsbo = false;
let currentMode = "page"; // page | missing_fsbo | missing_agency

function normUrl(u) {
  return String(u || "").split("?")[0].replace(/\/+$/, "");
}

function isDetailTabUrl(url) {
  const u = (url || "").toLowerCase();
  if (
    u.includes("sahibinden.com/ilan/emlak-") ||
    u.includes("sahibinden.com/listing/real-estate-") ||
    u.includes("sahibinden.com/listing/emlak-")
  ) {
    return true;
  }
  if (u.includes("hepsiemlak.com/") && /-\d{6,12}(?:\/|$|\?)/.test(u)) return true;
  return false;
}

function parseTrDate(text) {
  if (!text) return null;
  const low = text.toLowerCase().trim();
  const now = new Date();
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  if (low.includes("bugün") || low.includes("bugun")) return today;
  if (low.includes("dün") || low.includes("dun")) {
    const d = new Date(today);
    d.setDate(d.getDate() - 1);
    return d;
  }
  const dot = low.match(/(\d{1,2})\.(\d{1,2})\.(\d{4})/);
  if (dot) return new Date(parseInt(dot[3], 10), parseInt(dot[2], 10) - 1, parseInt(dot[1], 10));

  const words = low.match(/(\d{1,2})\s+([a-zçğıöşü]+)\s*(\d{4})?/i);
  if (words && MONTHS_TR[words[2]] !== undefined) {
    const yr = words[3] ? parseInt(words[3], 10) : now.getFullYear();
    return new Date(yr, MONTHS_TR[words[2]], parseInt(words[1], 10));
  }
  return null;
}

function isAgencyItem(it) {
  const st = (it.seller_type || "").toLowerCase();
  return (
    st.includes("emlak") ||
    st.includes("ofis") ||
    st.includes("firma") ||
    st.includes("inşaat") ||
    st.includes("insaat") ||
    st.includes("müteahhit") ||
    st.includes("banka") ||
    it.archiveState === "agency" ||
    it.archiveState === "agency_needs_detail"
  );
}

function isItemComplete(it) {
  return (
    it.archiveState === "complete" ||
    it.archiveState === "agency" ||
    it.archiveState === "closed" ||
    it.archiveState === "inactive"
  );
}

function passesFilter(item) {
  if ((currentMode === "missing_fsbo" || currentMode === "missing_agency") && isItemComplete(item)) {
    return false;
  }
  if (currentMode === "page" && onlyFsbo && isAgencyItem(item)) {
    return false;
  }
  if (maxDaysFilter === "all") return true;
  const dt = parseTrDate(item.listing_date);
  if (!dt) return true;
  const now = new Date();
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const diffDays = Math.floor((today - dt) / 86400000);
  return diffDays <= parseInt(maxDaysFilter, 10);
}

function formatPrice(p) {
  if (!p) return "-";
  return Number(p).toLocaleString("tr-TR") + " TL";
}

function setStatus(msg, isErr = false) {
  const el = document.getElementById("status-msg");
  el.textContent = msg;
  el.className = isErr ? "status err" : "status";
}

function archiveBadgeHtml(it) {
  if (it.archiveState === "complete") return '<span class="badge badge-done">✅ Detay Tam</span>';
  if (it.archiveState === "inactive") return '<span class="badge badge-dead">🔴 Yayında Değil</span>';
  if (it.archiveState === "agency") return '<span class="badge badge-agency">🏢 Ofis Tam</span>';
  if (it.archiveState === "agency_needs_detail") {
    return `<span class="badge badge-miss">🏢 Ofis Eksik: ${it.missing_hint || "Detay"}</span>`;
  }
  if (it.archiveState === "closed") return '<span class="badge badge-agency">📁 Kapalı</span>';
  if (it.archiveState === "needs_detail" || it.missing_hint) {
    return `<span class="badge badge-miss">⚠️ Eksik: ${it.missing_hint || "Detay"}</span>`;
  }
  if (it.archiveState === "new") return '<span class="badge badge-new">🆕 Yeni</span>';
  return "";
}

function applySyncedMapToItems(syncedMap) {
  if (!syncedMap || !allItems.length) return;
  let changed = false;
  for (const it of allItems) {
    const u = normUrl(it.url);
    const hit = (u && syncedMap[u]) || (it.external_id && syncedMap[`id:${it.external_id}`]);
    if (hit && hit.has_detail) {
      const targetState = hit.inactive ? "inactive" : (isAgencyItem(it) ? "agency" : "complete");
      if (it.archiveState !== targetState) {
        it.archiveState = targetState;
        it.missing_hint = hit.inactive ? "Yayında Değil" : "";
        changed = true;
      }
    }
  }
  if (changed) renderList();
}

function needsPriceOrDetailSync(it) {
  if (!isItemComplete(it)) return true;
  if (it.archiveState === "inactive") return false;
  const curP = Number(it.price || 0);
  const archP = Number(it.archivedPrice || 0);
  if (curP > 0 && archP > 0 && curP !== archP) return true;
  if (it.priceUpdatedToday) return false;
  return true;
}

function renderList() {
  const box = document.getElementById("list-box");
  const visible = allItems.filter(passesFilter);
  const missCount = visible.filter((x) => !isItemComplete(x)).length;
  const syncCount = visible.filter(needsPriceOrDetailSync).length;
  document.getElementById("count-visible").textContent = String(visible.length);
  document.getElementById("count-missing").textContent = String(missCount);

  const runBtn = document.getElementById("btn-smart-run");
  if (runBtn) {
    if (currentMode === "page") {
      if (missCount > 0) {
        runBtn.textContent = `⚡ Kaydet & ${missCount} Eksiği Çek`;
      } else if (syncCount > 0) {
        runBtn.textContent = `💾 Fiyatları Güncelle (${syncCount})`;
      } else {
        runBtn.textContent = "✅ Hepsi Bugün Güncel";
      }
    } else {
      runBtn.textContent = missCount > 0
        ? `🚀 Eksikleri Aç & Çek (${missCount})`
        : "✅ Eksik Kalmadı";
    }
  }

  box.innerHTML = "";
  if (!visible.length) {
    box.innerHTML = '<div class="empty">Bu görünümde uygun emlak ilanı yok.<br/>Sahibinden/Hepsiemlak emlak arama sayfasına geçip <b>🔄 Tara</b>\'ya basabilirsiniz.</div>';
    return;
  }

  visible.forEach((it, idx) => {
    const done = isItemComplete(it);
    const checkedAttr = done ? "" : "checked";
    const row = document.createElement("label");
    row.className = done ? "item is-done" : "item";
    const m2Str = (it.gross_sqm || it.net_sqm)
      ? `📐 Brüt ${it.gross_sqm || "-"} / Net ${it.net_sqm || "-"}`
      : "";
    const photoCount = Array.isArray(it.photo_urls) ? it.photo_urls.length : 0;
    const contactBits = [
      it.advertiser_name ? `👤 ${it.advertiser_name}` : "",
      it.advertiser_phone ? `📞 ${it.advertiser_phone}` : "",
      it.seller_type ? `🏷 ${it.seller_type}` : "",
      m2Str,
      photoCount > 1 ? `📷 ${photoCount}` : "",
    ].filter(Boolean).join(" • ");
    const badge = archiveBadgeHtml(it);
    row.innerHTML = `
      <input type="checkbox" class="item-chk" data-idx="${idx}" ${checkedAttr} />
      <div class="item-body">
        ${badge ? `<div class="item-head">${badge}${it.external_id ? `<span class="item-meta">#${it.external_id}</span>` : ""}</div>` : ""}
        <div class="item-title" title="${(it.title || "").replace(/"/g, "&quot;")}">${it.title || "İlan"}</div>
        <div class="item-meta">
          <span class="item-price">${formatPrice(it.price)}</span>
          ${it.listing_date ? ` • ${it.listing_date}` : ""}
          ${it.location_text ? ` • ${it.location_text}` : ""}
        </div>
        ${contactBits ? `<div class="item-meta">${contactBits}</div>` : ""}
      </div>
      ${it.url ? `<button type="button" class="item-open" data-url="${it.url.replace(/"/g, "&quot;")}" title="Tek sekmede aç">🔗</button>` : ""}
    `;
    box.appendChild(row);
  });

  box.querySelectorAll(".item-open").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.preventDefault();
      e.stopPropagation();
      const u = btn.getAttribute("data-url");
      if (!u) return;
      chrome.tabs.create({ url: u, active: false }, () => {
        setTimeout(refreshOpenTabsCount, 300);
      });
    });
  });
}

async function refreshOpenTabsCount() {
  try {
    let tabs = await chrome.tabs.query({ lastFocusedWindow: true });
    let count = tabs.filter((t) => isDetailTabUrl(t.url)).length;
    if (count === 0) {
      tabs = await chrome.tabs.query({});
      count = tabs.filter((t) => isDetailTabUrl(t.url)).length;
    }
    document.getElementById("count-open").textContent = String(count);
    document.getElementById("btn-collect-open").disabled = count === 0;
  } catch {
    document.getElementById("count-open").textContent = "0";
  }
}

async function annotateArchiveStatus(items) {
  if (!items.length) return;
  const cfg = await chrome.storage.local.get(["serverUrl", "apiKey", "telegramUserId"]);
  if (!cfg.apiKey) return;
  const serverUrl = (cfg.serverUrl || DEFAULT_URL).replace(/\/+$/, "");
  try {
    const resp = await fetch(`${serverUrl}/api/fsbo-check`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Api-Key": cfg.apiKey },
      body: JSON.stringify({
        telegram_user_id: parseInt(cfg.telegramUserId || "0", 10) || 0,
        items: items.map((x) => ({ url: x.url, external_id: x.external_id || "" })),
      }),
    });
    const data = await resp.json();
    if (!resp.ok || !data.ok || !Array.isArray(data.results)) return;
    const byExt = new Map();
    const byUrl = new Map();
    for (const r of data.results) {
      if (r.external_id) byExt.set(String(r.external_id), r);
      if (r.url) byUrl.set(normUrl(r.url), r);
    }
    for (const it of items) {
      const hit = (it.external_id && byExt.get(String(it.external_id))) || byUrl.get(normUrl(it.url));
      if (hit) {
        it.archiveState = hit.state;
        it.missing_hint = hit.missing_hint || "";
        it.priceUpdatedToday = Boolean(hit.price_updated_today);
        it.archivedPrice = Number(hit.archived_price || 0);
      }
    }
    const { syncedMap } = await chrome.storage.local.get(["syncedMap"]);
    applySyncedMapToItems(syncedMap);
    renderList();
  } catch {
    // sessizce geç
  }
}

function setActiveModeTab(mode) {
  currentMode = mode;
  document.querySelectorAll(".mode-tab").forEach((b) => {
    b.classList.toggle("active", b.getAttribute("data-mode") === mode);
  });
  document.getElementById("date-filters").classList.toggle("hidden", mode !== "page");
  document.getElementById("wrap-only-fsbo").classList.toggle("hidden", mode !== "page");
}

async function scanActiveTab() {
  setActiveModeTab("page");
  setStatus("");
  const box = document.getElementById("list-box");
  box.innerHTML = '<div class="empty">Aktif sekme taranıyor...</div>';
  try {
    const tabs = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
    const tab = tabs && tabs[0];
    if (!tab || !tab.id) {
      box.innerHTML = '<div class="empty">Aktif tarayıcı sekmesi bulunamadı.</div>';
      return;
    }
    const res = await chrome.scripting.executeScript({
      target: { tabId: tab.id },
      files: ["content_extractor.js"],
    });
    const payload = res && res[0] ? res[0].result : null;
    allItems = payload && Array.isArray(payload.items) ? payload.items : [];
    renderList();
    if (allItems.length) {
      await annotateArchiveStatus(allItems);
      const vis = allItems.filter(passesFilter);
      const missCnt = vis.filter((x) => !isItemComplete(x)).length;
      const doneCnt = vis.length - missCnt;
      setStatus(`📊 ${vis.length} ilan: ${missCnt} detayı eksik/yeni, ${doneCnt} detay tam (yalnızca fiyat güncellenir).`);
    }
  } catch (err) {
    box.innerHTML = `<div class="empty">Bu sayfa taranamıyor: ${err.message}</div>`;
  }
}

async function loadMissingList(mode) {
  setActiveModeTab(mode === "agency" ? "missing_agency" : "missing_fsbo");
  const cfg = await chrome.storage.local.get(["serverUrl", "apiKey", "telegramUserId"]);
  const serverUrl = (cfg.serverUrl || DEFAULT_URL).replace(/\/+$/, "");
  if (!cfg.apiKey) {
    document.getElementById("settings-panel").classList.remove("hidden");
    return setStatus("⚠️ Önce ⚙️ Ayarlar'dan API Anahtarını girin.", true);
  }
  const isAg = mode === "agency";
  setStatus(isAg ? "⏳ Detayı eksik ofis ilanları yükleniyor..." : "⏳ Detayı eksik FSBO ilanları yükleniyor...");
  try {
    const uid = encodeURIComponent(cfg.telegramUserId || "0");
    const resp = await fetch(`${serverUrl}/api/missing-detail-links?uid=${uid}&mode=${encodeURIComponent(mode)}`, {
      headers: { "X-Api-Key": cfg.apiKey },
    });
    const data = await resp.json();
    if (!resp.ok || !data.ok) {
      return setStatus(`❌ Hata: ${data.error || resp.status}`, true);
    }
    allItems = (Array.isArray(data.items) ? data.items : []).map((x) => ({
      ...x,
      archiveState: isAg ? "agency_needs_detail" : "needs_detail",
    }));
    const { syncedMap } = await chrome.storage.local.get(["syncedMap"]);
    applySyncedMapToItems(syncedMap);
    maxDaysFilter = "all";
    renderList();
    const rem = allItems.filter((x) => !isItemComplete(x)).length;
    setStatus(
      rem
        ? `📥 ${rem} eksik ${isAg ? "ofis ilanı" : "FSBO"} hazır. Tek tıkla açıp detay çekebilirsiniz.`
        : (isAg ? "🎉 Detayı eksik ofis ilanı kalmadı!" : "🎉 Detayı eksik FSBO kalmadı!")
    );
  } catch (err) {
    setStatus(`❌ Sunucuya ulaşılamadı: ${err.message}`, true);
  }
}

function getSelectedItems(onlyMissing = false) {
  const visible = allItems.filter(passesFilter);
  const chosen = [];
  document.querySelectorAll(".item-chk").forEach((chk) => {
    if (chk.checked) {
      const idx = parseInt(chk.getAttribute("data-idx"), 10);
      const it = visible[idx];
      if (!it) return;
      if (onlyMissing && isItemComplete(it)) return;
      chosen.push(it);
    }
  });
  return chosen;
}

async function loadSettings() {
  const cfg = await chrome.storage.local.get([
    "serverUrl",
    "apiKey",
    "telegramUserId",
    "passiveCapture",
    "passiveListCapture",
    "closeAfterCollect",
    "autoNextPage",
  ]);
  document.getElementById("cfg-url").value = cfg.serverUrl || DEFAULT_URL;
  document.getElementById("cfg-key").value = cfg.apiKey || "";
  document.getElementById("cfg-uid").value = cfg.telegramUserId || "";
  document.getElementById("chk-passive").checked = cfg.passiveCapture === undefined ? true : Boolean(cfg.passiveCapture);
  document.getElementById("chk-passive-list").checked = cfg.passiveListCapture === undefined ? true : Boolean(cfg.passiveListCapture);
  document.getElementById("chk-close-after").checked = cfg.closeAfterCollect === undefined ? true : Boolean(cfg.closeAfterCollect);
  const autoNextEl = document.getElementById("chk-auto-next");
  if (autoNextEl) autoNextEl.checked = Boolean(cfg.autoNextPage);
}

async function navigateActiveTab(targetUrl, statusMsg = "") {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (tab && tab.id) {
    await chrome.tabs.update(tab.id, { url: targetUrl });
  } else {
    await chrome.tabs.create({ url: targetUrl });
  }
  if (statusMsg) setStatus(statusMsg);
}

async function renderShortcuts() {
  const listEl = document.getElementById("shortcuts-list");
  if (!listEl) return;
  const { customShortcuts } = await chrome.storage.local.get(["customShortcuts"]);
  const customs = Array.isArray(customShortcuts) ? customShortcuts : [];
  listEl.innerHTML = "";
  const allSc = [
    ...DEFAULT_MERKEZ_SHORTCUTS.map((s) => ({ ...s, custom: false })),
    ...customs.map((s) => ({ ...s, custom: true })),
  ];
  for (const sc of allSc) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "sc-btn";
    btn.title = sc.url;
    btn.innerHTML = `<span>${sc.label}</span>${sc.custom ? `<span class="sc-del" data-del="${sc.id}" title="Kısayolu sil">×</span>` : ""}`;
    btn.addEventListener("click", async (e) => {
      const delId = e.target && e.target.getAttribute ? e.target.getAttribute("data-del") : "";
      if (delId) {
        e.stopPropagation();
        const next = customs.filter((x) => x.id !== delId);
        await chrome.storage.local.set({ customShortcuts: next });
        renderShortcuts();
        return;
      }
      await navigateActiveTab(sc.url, `📍 ${sc.label} açılıyor...`);
    });
    listEl.appendChild(btn);
  }
}

function computeSinceLastBucket(lastScanAt) {
  if (!lastScanAt) return { param: "3days", label: "Son 3 Gün" };
  const diffDays = (Date.now() - Number(lastScanAt)) / 86400000;
  if (diffDays <= 1.2) return { param: "1day", label: "Son 24 Saat" };
  if (diffDays <= 3.2) return { param: "3days", label: "Son 3 Gün" };
  if (diffDays <= 7.2) return { param: "7days", label: "Son 7 Gün" };
  if (diffDays <= 15.2) return { param: "15days", label: "Son 15 Gün" };
  return { param: "30days", label: "Son 30 Gün" };
}

function formatLastScan(ts) {
  if (!ts) return "🕒 Son tarama: henüz yok";
  const d = new Date(Number(ts));
  const diffH = Math.max(0, Math.floor((Date.now() - Number(ts)) / 3600000));
  const ago = diffH < 1 ? "az önce" : diffH < 24 ? `${diffH}s önce` : `${Math.floor(diffH / 24)}g önce`;
  const dd = String(d.getDate()).padStart(2, "0");
  const mm = String(d.getMonth() + 1).padStart(2, "0");
  const hh = String(d.getHours()).padStart(2, "0");
  const mi = String(d.getMinutes()).padStart(2, "0");
  return `🕒 Son: ${dd}.${mm} ${hh}:${mi} (${ago})`;
}

async function refreshLastScanUI() {
  const { lastScanAt } = await chrome.storage.local.get(["lastScanAt"]);
  const lbl = document.getElementById("last-scan-lbl");
  const btn = document.getElementById("btn-since-last");
  if (lbl) lbl.textContent = formatLastScan(lastScanAt);
  if (btn) {
    const b = computeSinceLastBucket(lastScanAt);
    btn.textContent = `🆕 Yeni İlanlar (${b.label})`;
  }
}

async function syncOpenStateUI() {
  const { openCollectState } = await chrome.storage.local.get(["openCollectState"]);
  if (!openCollectState) return;
  const ageMs = Date.now() - (openCollectState.updatedAt || 0);
  const running = Boolean(openCollectState.batchRunning) && ageMs < 120000;
  document.getElementById("btn-smart-run").classList.toggle("hidden", running);
  document.getElementById("btn-batch-stop").classList.toggle("hidden", !running);
  if (ageMs < 120000 && openCollectState.message) {
    setStatus(openCollectState.message, Boolean(openCollectState.isError));
  }
}

document.addEventListener("DOMContentLoaded", async () => {
  await loadSettings();
  await renderShortcuts();
  await refreshLastScanUI();
  await refreshOpenTabsCount();
  await scanActiveTab();
  await syncOpenStateUI();

  document.getElementById("btn-add-shortcut").addEventListener("click", async () => {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (!tab || !tab.url || !tab.url.includes("sahibinden.com")) {
      return setStatus("⚠️ Kısayol eklemek için bir Sahibinden arama sayfası açın.", true);
    }
    const cleanTitle = (tab.title || "Özel Arama")
      .replace(/\s*[-|].*sahibinden.*$/i, "")
      .replace(/Kütahya\s*Merkez\s*/i, "")
      .trim()
      .slice(0, 22) || "Merkez Arama";
    const label = window.prompt("Kısayol adı:", `⭐ ${cleanTitle}`);
    if (!label || !label.trim()) return;
    const { customShortcuts } = await chrome.storage.local.get(["customShortcuts"]);
    const customs = Array.isArray(customShortcuts) ? customShortcuts : [];
    customs.push({ id: `c_${Date.now()}`, label: label.trim().slice(0, 28), url: tab.url });
    await chrome.storage.local.set({ customShortcuts: customs.slice(-8) });
    await renderShortcuts();
    setStatus(`⭐ "${label.trim()}" kısayollara eklendi.`);
  });

  document.getElementById("btn-since-last").addEventListener("click", async () => {
    const { lastScanAt } = await chrome.storage.local.get(["lastScanAt"]);
    const bucket = computeSinceLastBucket(lastScanAt);
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    let targetUrl = `https://www.sahibinden.com/emlak/kutahya-merkez?date=${bucket.param}&pagingSize=50&sorting=date_desc`;
    if (tab && tab.url) {
      try {
        const u = new URL(tab.url);
        const lowP = u.pathname.toLowerCase();
        if (
          u.hostname.includes("sahibinden.com") &&
          !lowP.startsWith("/ilan/") &&
          !lowP.startsWith("/listing/") &&
          (lowP.includes("emlak") || lowP.includes("satilik") || lowP.includes("kiralik") || lowP.includes("arsa") || lowP.includes("konut") || lowP.includes("is-yeri"))
        ) {
          u.searchParams.set("date", bucket.param);
          u.searchParams.set("pagingSize", "50");
          u.searchParams.set("sorting", "date_desc");
          u.searchParams.delete("pagingOffset");
          targetUrl = u.toString();
        }
      } catch {}
    }
    await navigateActiveTab(targetUrl, `🆕 ${bucket.label} tarih aralığı açıldı (en yeniden eskiye).`);
  });

  document.getElementById("btn-scan-pages").addEventListener("click", async () => {
    const cfg = await chrome.storage.local.get(["apiKey"]);
    if (!cfg.apiKey) {
      document.getElementById("settings-panel").classList.remove("hidden");
      return setStatus("⚠️ Önce ⚙️ Ayarlar'dan API Anahtarını girin.", true);
    }
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (!tab || !tab.id || !tab.url || (!tab.url.includes("sahibinden.com/") && !tab.url.includes("hepsiemlak.com/"))) {
      return setStatus("⚠️ Önce bir Sahibinden veya Hepsiemlak arama listesi açın.", true);
    }
    if (isDetailTabUrl(tab.url)) {
      return setStatus("⚠️ Bu buton arama listesi içindir; tekil ilanda değil.", true);
    }
    const maxPages = parseInt(document.getElementById("list-scan-pages").value || "5", 10) || 5;
    setStatus(`🛡️ Korumalı liste tarama başlatılıyor (en fazla ${maxPages} sayfa, 3–5 sn aralık)...`);
    chrome.runtime.sendMessage({
      type: "SCAN_LIST_PAGES_GUARDED",
      tabId: tab.id,
      maxPages,
    });
  });

  document.getElementById("btn-next-page").addEventListener("click", async () => {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (!tab || !tab.id || !tab.url) return setStatus("Aktif arama sekmesi bulunamadı.", true);
    chrome.runtime.sendMessage(
      {
        type: "NEXT_PAGE",
        tabId: tab.id,
        allowOffsetFallback: true,
        itemCount: allItems.length,
      },
      (res) => {
        if (chrome.runtime.lastError) {
          return setStatus(`❌ Sayfa geçişi yapılamadı: ${chrome.runtime.lastError.message}`, true);
        }
        if (res && res.ok) {
          setStatus("➡️ Sonraki sayfaya geçiliyor (otomatik kaydedilecek)...");
        } else {
          setStatus((res && res.error) || "⚠️ Bu sayfada sonraki sayfa bulunamadı.", true);
        }
      }
    );
  });

  chrome.storage.onChanged.addListener((changes, area) => {
    if (area !== "local") return;
    if (changes.openCollectState) {
      syncOpenStateUI();
      refreshOpenTabsCount();
    }
    if (changes.lastScanAt) {
      refreshLastScanUI();
    }
    if (changes.syncedMap && changes.syncedMap.newValue) {
      applySyncedMapToItems(changes.syncedMap.newValue);
    }
  });

  let autoScanTimer = null;
  const scheduleAutoRescan = () => {
    if (currentMode !== "page") return;
    clearTimeout(autoScanTimer);
    autoScanTimer = setTimeout(() => {
      if (currentMode === "page") scanActiveTab();
    }, 550);
  };

  if (chrome.tabs && chrome.tabs.onRemoved) {
    chrome.tabs.onRemoved.addListener(() => setTimeout(refreshOpenTabsCount, 200));
    chrome.tabs.onCreated.addListener(() => setTimeout(refreshOpenTabsCount, 300));
    if (chrome.tabs.onActivated) {
      chrome.tabs.onActivated.addListener(() => {
        setTimeout(refreshOpenTabsCount, 200);
        scheduleAutoRescan();
      });
    }
    chrome.tabs.onUpdated.addListener((_id, info, tab) => {
      if (info.url || info.status === "complete") setTimeout(refreshOpenTabsCount, 200);
      if (info.status === "complete" && tab && tab.active) scheduleAutoRescan();
    });
  }

  document.getElementById("tab-page").addEventListener("click", scanActiveTab);
  document.getElementById("tab-missing-fsbo").addEventListener("click", () => loadMissingList("fsbo"));
  document.getElementById("tab-missing-agency").addEventListener("click", () => loadMissingList("agency"));

  // TEK ANA BUTON: Önce sayfadaki tüm ilanları kaydet + fiyatları güncelle, sonra sadece detayı eksikleri açıp çekip kapat!
  document.getElementById("btn-smart-run").addEventListener("click", async () => {
    const cfg = await chrome.storage.local.get(["serverUrl", "apiKey", "telegramUserId"]);
    const serverUrl = (cfg.serverUrl || DEFAULT_URL).replace(/\/+$/, "");
    if (!cfg.apiKey) {
      document.getElementById("settings-panel").classList.remove("hidden");
      return setStatus("⚠️ Önce ⚙️ Ayarlar'dan API Anahtarını girin.", true);
    }

    let saveSummary = "";
    if (currentMode === "page") {
      const visible = allItems.filter(passesFilter);
      if (!visible.length) return setStatus("Bu sayfada işlenecek emlak ilanı yok.", true);
      const toSync = visible.filter(needsPriceOrDetailSync);
      const skippedToday = visible.length - toSync.length;
      if (toSync.length > 0) {
        setStatus(`⏳ ${toSync.length} ilan kaydediliyor${skippedToday ? ` (${skippedToday} bugün güncel atlandı)` : ""}...`);
        try {
          const resp = await fetch(`${serverUrl}/api/fsbo-ingest`, {
            method: "POST",
            headers: { "Content-Type": "application/json", "X-Api-Key": cfg.apiKey },
            body: JSON.stringify({
              telegram_user_id: parseInt(cfg.telegramUserId || "0", 10) || 0,
              items: toSync,
            }),
          });
          const data = await resp.json();
          if (!resp.ok || !data.ok) {
            return setStatus(`❌ Hata: ${data.error || resp.status}`, true);
          }
          const parts = [];
          if (data.fsbo_added) parts.push(`${data.fsbo_added} yeni FSBO`);
          if (data.agency_added) parts.push(`${data.agency_added} ofis arşivi`);
          if (data.updated) parts.push(`${data.updated} güncellendi`);
          if (skippedToday) parts.push(`${skippedToday} bugün güncel atlandı`);
          saveSummary = parts.join(", ") || "fiyatlar güncel";
          await chrome.storage.local.set({ lastScanAt: Date.now() });
          await refreshLastScanUI();
          await annotateArchiveStatus(allItems);
        } catch (err) {
          return setStatus(`❌ Sunucuya ulaşılamadı: ${err.message}`, true);
        }
      } else {
        saveSummary = `${skippedToday} ilan zaten bugün güncel (atlandı)`;
      }
    }

    const rawBatchVal = document.getElementById("batch-size").value || "5";
    const isAllMode = rawBatchVal === "all";
    const count = isAllMode ? 60 : (parseInt(rawBatchVal, 10) || 5);
    const allIncomplete = getSelectedItems(true).filter((x) => x.url);
    const autoNextEl = document.getElementById("chk-auto-next");
    const autoNextPage = Boolean(currentMode === "page" && autoNextEl && autoNextEl.checked);
    const [activeTab] = autoNextPage
      ? await chrome.tabs.query({ active: true, lastFocusedWindow: true })
      : [null];
    const sourceTabId = activeTab && activeTab.id ? activeTab.id : null;

    if (!allIncomplete.length) {
      if (autoNextPage && sourceTabId) {
        const prefix = saveSummary ? `✅ ${saveSummary}` : "✅ Bu sayfa tamam";
        setStatus(`${prefix} • ⏳ 3–5 sn sonra sonraki sayfaya geçiliyor...`);
        chrome.runtime.sendMessage({
          type: "ADVANCE_AFTER_DELAY",
          tabId: sourceTabId,
          prefix,
        });
        return;
      }
      return setStatus(
        saveSummary
          ? `✅ Kaydedildi (${saveSummary}). Detayı eksik ilan kalmadı — tam olanlarda yalnızca fiyat güncellendi!`
          : "🎉 Bu listede detayı eksik ilan kalmadı!"
      );
    }

    const batch = allIncomplete.slice(0, count);
    const remainingAfter = Math.max(0, allIncomplete.length - batch.length);
    const closeAfter = document.getElementById("chk-close-after").checked;
    setStatus(
      `${saveSummary ? `✅ ${saveSummary} • ` : ""}${isAllMode ? `🛡️ Korumalı mod: ${batch.length} ilan sırayla (10'da bir molalı) çekiliyor...` : `🚀 ${batch.length} eksik ilan kontrollü açılıyor...`}`
    );
    chrome.runtime.sendMessage({
      type: "OPEN_BATCH_TABS",
      urls: batch.map((t) => t.url),
      closeAfter,
      remainingAfter,
      safeAllMode: isAllMode,
      autoNextPage,
      sourceTabId,
    });
  });

  document.getElementById("btn-batch-stop").addEventListener("click", () => {
    chrome.runtime.sendMessage({ type: "STOP_BATCH_TABS" });
  });

  document.getElementById("btn-close-open").addEventListener("click", () => {
    chrome.runtime.sendMessage({ type: "CLOSE_DETAIL_TABS" });
  });

  document.getElementById("btn-collect-open").addEventListener("click", async () => {
    const cfg = await chrome.storage.local.get(["apiKey"]);
    if (!cfg.apiKey) {
      document.getElementById("settings-panel").classList.remove("hidden");
      return setStatus("⚠️ Önce ⚙️ Ayarlar'dan API Anahtarını girin.", true);
    }
    const closeAfter = document.getElementById("chk-close-after").checked;
    setStatus("⏳ Açık ilan sekmeleri okunuyor...");
    chrome.runtime.sendMessage({ type: "COLLECT_OPEN_TABS", closeAfter });
  });

  document.getElementById("chk-passive").addEventListener("change", async (e) => {
    await chrome.storage.local.set({ passiveCapture: e.target.checked });
    setStatus(e.target.checked ? "🟢 Otomatik ilan kaydı açıldı." : "⚪ Otomatik ilan kaydı kapatıldı.");
  });

  document.getElementById("chk-passive-list").addEventListener("change", async (e) => {
    await chrome.storage.local.set({ passiveListCapture: e.target.checked });
    setStatus(e.target.checked ? "🟢 Gezilen arama listeleri otomatik kaydedilecek." : "⚪ Liste otomatik kaydı kapatıldı.");
  });

  document.getElementById("chk-close-after").addEventListener("change", async (e) => {
    await chrome.storage.local.set({ closeAfterCollect: e.target.checked });
  });

  document.getElementById("chk-auto-next").addEventListener("change", async (e) => {
    await chrome.storage.local.set({ autoNextPage: e.target.checked });
    setStatus(
      e.target.checked
        ? "➡️ İşlem bitince 3–5 sn sonra otomatik sonraki sayfaya geçilecek."
        : "⚪ Otomatik sonraki sayfa geçişi kapatıldı."
    );
  });

  document.getElementById("chk-only-fsbo").addEventListener("change", (e) => {
    onlyFsbo = e.target.checked;
    renderList();
  });

  document.getElementById("btn-settings-toggle").addEventListener("click", () => {
    document.getElementById("settings-panel").classList.toggle("hidden");
  });

  document.getElementById("btn-save-cfg").addEventListener("click", async () => {
    const serverUrl = document.getElementById("cfg-url").value.trim().replace(/\/+$/, "") || DEFAULT_URL;
    const apiKey = document.getElementById("cfg-key").value.trim();
    const telegramUserId = document.getElementById("cfg-uid").value.trim();
    await chrome.storage.local.set({ serverUrl, apiKey, telegramUserId });
    document.getElementById("settings-panel").classList.add("hidden");
    setStatus("✅ Ayarlar kaydedildi.");
  });

  document.querySelectorAll(".chip").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".chip").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      maxDaysFilter = btn.getAttribute("data-days");
      renderList();
    });
  });

  document.getElementById("chk-select-all").addEventListener("change", (e) => {
    const visible = allItems.filter(passesFilter);
    document.querySelectorAll(".item-chk").forEach((c) => {
      const idx = parseInt(c.getAttribute("data-idx"), 10);
      const it = visible[idx];
      c.checked = e.target.checked ? Boolean(it && !isItemComplete(it)) : false;
    });
  });

  document.getElementById("btn-rescan").addEventListener("click", async () => {
    await refreshOpenTabsCount();
    if (currentMode === "page") await scanActiveTab();
    else await loadMissingList(currentMode === "missing_agency" ? "agency" : "fsbo");
  });

  document.getElementById("btn-copy").addEventListener("click", async () => {
    const selected = getSelectedItems(false);
    if (!selected.length) return setStatus("Seçili ilan yok.", true);
    const urlsOnly = selected.map((x) => x.url).filter(Boolean).join("\n");
    await navigator.clipboard.writeText(urlsOnly);
    setStatus(`📋 ${selected.length} ilan linki kopyalandı!`);
  });
});
