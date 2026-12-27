const DEFAULT_URL = "http://34.74.169.214:8787";

const MONTHS_TR = {
  ocak: 0, subat: 1, "şubat": 1, mart: 2, nisan: 3, mayis: 4, "mayıs": 4,
  haziran: 5, temmuz: 6, agustos: 7, "ağustos": 7, eylul: 8, "eylül": 8,
  ekim: 9, kasim: 10, "kasım": 10, aralik: 11, "aralık": 11,
};

let allItems = [];
let maxDaysFilter = "all";
let hideAgencies = true;
let isMissingMode = false;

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

function isItemComplete(it) {
  return (
    it.archiveState === "complete" ||
    it.archiveState === "agency" ||
    it.archiveState === "closed" ||
    it.archiveState === "inactive"
  );
}

function passesFilter(item) {
  if (!isMissingMode && hideAgencies && isAgencyItem(item)) {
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
    const targetState = hit && hit.inactive ? "inactive" : "complete";
    if (hit && hit.has_detail && it.archiveState !== targetState) {
      it.archiveState = targetState;
      it.missing_hint = hit.inactive ? "Yayında Değil" : "";
      changed = true;
    }
  }
  if (changed) renderList();
}

function isAgencyItem(it) {
  return (
    (it.seller_type || "").toLowerCase().includes("emlak") ||
    it.archiveState === "agency" ||
    it.archiveState === "agency_needs_detail"
  );
}

function renderList() {
  const box = document.getElementById("list-box");
  const visible = allItems.filter(passesFilter);
  const agencyList = allItems.filter(isAgencyItem);
  document.getElementById("count-visible").textContent = String(visible.length);
  const agCntEl = document.getElementById("count-agency");
  const agBtnEl = document.getElementById("btn-archive-agencies");
  if (agCntEl) agCntEl.textContent = String(agencyList.length);
  if (agBtnEl) agBtnEl.disabled = isMissingMode || agencyList.length === 0;
  document.getElementById("btn-send").disabled = isMissingMode;
  box.innerHTML = "";

  if (!visible.length) {
    box.innerHTML = '<div class="empty">Bu sayfada uygun ilan bulunamadı.<br/>Sahibinden/Hepsiemlak arama listesinde FSBO toplayabilir veya "📥 Detayı Eksik FSBO\'lar" ile eksikleri açabilirsiniz.</div>';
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
        <div class="item-title" title="${it.title.replace(/"/g, "&quot;")}">${it.title}</div>
        <div class="item-meta">
          <span class="item-price">${formatPrice(it.price)}</span>
          ${it.listing_date ? ` • ${it.listing_date}` : ""}
          ${it.location_text ? ` • ${it.location_text}` : ""}
        </div>
        ${contactBits ? `<div class="item-meta">${contactBits}</div>` : ""}
      </div>
      ${it.url ? `<button type="button" class="item-open" data-url="${it.url.replace(/"/g, "&quot;")}" title="Tek sekmede aç">🔗 Aç</button>` : ""}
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
      }
    }
    const { syncedMap } = await chrome.storage.local.get(["syncedMap"]);
    applySyncedMapToItems(syncedMap);
    renderList();
  } catch {
    // sessizce geç
  }
}

async function scanActiveTab() {
  isMissingMode = false;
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
      const missCnt = allItems.filter((x) => !isItemComplete(x) && passesFilter(x)).length;
      const doneCnt = allItems.filter((x) => x.archiveState === "complete").length;
      if (doneCnt || missCnt) {
        setStatus(`📊 Arşiv kontrolü: ${missCnt} detayı eksik/yeni, ${doneCnt} zaten tam.`);
      }
    }
  } catch (err) {
    box.innerHTML = `<div class="empty">Bu sayfa taranamıyor: ${err.message}</div>`;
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
    "closeAfterCollect",
  ]);
  document.getElementById("cfg-url").value = cfg.serverUrl || DEFAULT_URL;
  document.getElementById("cfg-key").value = cfg.apiKey || "";
  document.getElementById("cfg-uid").value = cfg.telegramUserId || "";
  const passiveOn = cfg.passiveCapture === undefined ? true : Boolean(cfg.passiveCapture);
  document.getElementById("chk-passive").checked = passiveOn;
  document.getElementById("chk-close-after").checked = Boolean(cfg.closeAfterCollect);
}

async function syncOpenStateUI() {
  const { openCollectState } = await chrome.storage.local.get(["openCollectState"]);
  if (!openCollectState) return;
  const ageMs = Date.now() - (openCollectState.updatedAt || 0);
  const running = Boolean(openCollectState.batchRunning) && ageMs < 120000;
  document.getElementById("btn-batch-open").classList.toggle("hidden", running);
  document.getElementById("btn-batch-stop").classList.toggle("hidden", !running);
  if (ageMs < 120000 && openCollectState.message) {
    setStatus(openCollectState.message, Boolean(openCollectState.isError));
  }
}

document.addEventListener("DOMContentLoaded", async () => {
  await loadSettings();
  await refreshOpenTabsCount();
  await scanActiveTab();
  await syncOpenStateUI();

  chrome.storage.onChanged.addListener((changes, area) => {
    if (area !== "local") return;
    if (changes.openCollectState) {
      syncOpenStateUI();
      refreshOpenTabsCount();
    }
    if (changes.syncedMap && changes.syncedMap.newValue) {
      applySyncedMapToItems(changes.syncedMap.newValue);
    }
  });

  if (chrome.tabs && chrome.tabs.onRemoved) {
    chrome.tabs.onRemoved.addListener(() => setTimeout(refreshOpenTabsCount, 200));
    chrome.tabs.onCreated.addListener(() => setTimeout(refreshOpenTabsCount, 300));
    chrome.tabs.onUpdated.addListener((_id, info) => {
      if (info.url || info.status === "complete") setTimeout(refreshOpenTabsCount, 200);
    });
  }

  document.getElementById("btn-batch-open").addEventListener("click", async () => {
    const cfg = await chrome.storage.local.get(["apiKey"]);
    if (!cfg.apiKey) {
      document.getElementById("settings-panel").classList.remove("hidden");
      return setStatus("⚠️ Önce ⚙️ Ayarlar'dan API Anahtarını girin.", true);
    }
    const count = parseInt(document.getElementById("batch-size").value || "5", 10) || 5;
    const targets = getSelectedItems(true).filter((x) => x.url).slice(0, count);
    if (!targets.length) {
      return setStatus("🎉 Seçili listede açılacak detayı eksik ilan kalmadı!", false);
    }
    const closeAfter = document.getElementById("chk-close-after").checked;
    chrome.runtime.sendMessage({
      type: "OPEN_BATCH_TABS",
      urls: targets.map((t) => t.url),
      closeAfter,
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
    setStatus("⏳ Açık ilan sekmeleri okunuyor ve FSBO'ya güncelleniyor...");
    chrome.runtime.sendMessage({ type: "COLLECT_OPEN_TABS", closeAfter });
  });

  document.getElementById("chk-passive").addEventListener("change", async (e) => {
    await chrome.storage.local.set({ passiveCapture: e.target.checked });
    setStatus(e.target.checked ? "🟢 Otomatik detay/fotoğraf güncelleme açıldı." : "⚪ Otomatik güncelleme kapatıldı.");
  });

  document.getElementById("chk-close-after").addEventListener("change", async (e) => {
    await chrome.storage.local.set({ closeAfterCollect: e.target.checked });
  });

  document.getElementById("chk-no-agency").addEventListener("change", (e) => {
    hideAgencies = e.target.checked;
    renderList();
  });

  document.getElementById("btn-select-missing").addEventListener("click", () => {
    const visible = allItems.filter(passesFilter);
    document.querySelectorAll(".item-chk").forEach((chk) => {
      const idx = parseInt(chk.getAttribute("data-idx"), 10);
      const it = visible[idx];
      chk.checked = Boolean(it && !isItemComplete(it));
    });
    const rem = getSelectedItems(true).length;
    setStatus(`⚠️ Detayı eksik/yeni ${rem} ilan seçildi.`);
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
    document.querySelectorAll(".item-chk").forEach((c) => { c.checked = e.target.checked; });
  });

  document.getElementById("btn-rescan").addEventListener("click", async () => {
    await refreshOpenTabsCount();
    await scanActiveTab();
  });

  async function loadMissingList(mode) {
    const cfg = await chrome.storage.local.get(["serverUrl", "apiKey", "telegramUserId"]);
    const serverUrl = (cfg.serverUrl || DEFAULT_URL).replace(/\/+$/, "");
    if (!cfg.apiKey) {
      document.getElementById("settings-panel").classList.remove("hidden");
      return setStatus("⚠️ Önce ⚙️ Ayarlar'dan API Anahtarını girin.", true);
    }
    const isAg = mode === "agency";
    setStatus(isAg ? "⏳ Detayı eksik ofis ilanları çekiliyor..." : "⏳ Detayı / fotoğrafı eksik FSBO kayıtları çekiliyor...");
    try {
      const uid = encodeURIComponent(cfg.telegramUserId || "0");
      const resp = await fetch(`${serverUrl}/api/missing-detail-links?uid=${uid}&mode=${encodeURIComponent(mode)}`, {
        headers: { "X-Api-Key": cfg.apiKey },
      });
      const data = await resp.json();
      if (!resp.ok || !data.ok) {
        return setStatus(`❌ Hata: ${data.error || resp.status}`, true);
      }
      isMissingMode = true;
      allItems = (Array.isArray(data.items) ? data.items : []).map((x) => ({
        ...x,
        archiveState: isAg ? "agency_needs_detail" : "needs_detail",
      }));
      const { syncedMap } = await chrome.storage.local.get(["syncedMap"]);
      applySyncedMapToItems(syncedMap);
      maxDaysFilter = "all";
      document.querySelectorAll(".chip").forEach((b) => {
        b.classList.toggle("active", b.getAttribute("data-days") === "all");
      });
      renderList();
      setStatus(
        allItems.length
          ? `📥 ${allItems.length} eksik ${isAg ? "ofis ilanı" : "FSBO"} yüklendi. "🚀 Eksikleri Sekmede Aç" ile 3/5/10'lu açıp detay+yaş+konum çekebilirsiniz.`
          : (isAg ? "🎉 Detayı eksik ofis ilanı kalmadı!" : "🎉 Detayı/fotoğrafı eksik açık FSBO kaydı kalmadı!")
      );
    } catch (err) {
      setStatus(`❌ Sunucuya ulaşılamadı: ${err.message}`, true);
    }
  }

  document.getElementById("btn-load-missing").addEventListener("click", () => loadMissingList("fsbo"));
  document.getElementById("btn-load-missing-agency").addEventListener("click", () => loadMissingList("agency"));

  document.getElementById("btn-copy").addEventListener("click", async () => {
    const selected = getSelectedItems(false);
    if (!selected.length) return setStatus("Seçili ilan yok.", true);
    const urlsOnly = selected.map((x) => x.url).filter(Boolean).join("\n");
    await navigator.clipboard.writeText(urlsOnly);
    setStatus(`📋 ${selected.length} saf ilan linki panoya kopyalandı!`);
  });

  document.getElementById("btn-archive-agencies").addEventListener("click", async () => {
    if (isMissingMode) return;
    const agencies = allItems.filter(isAgencyItem);
    if (!agencies.length) return setStatus("Bu sayfada arşivlenecek emlak ofisi ilanı yok.", true);
    const cfg = await chrome.storage.local.get(["serverUrl", "apiKey", "telegramUserId"]);
    const serverUrl = (cfg.serverUrl || DEFAULT_URL).replace(/\/+$/, "");
    if (!cfg.apiKey) {
      document.getElementById("settings-panel").classList.remove("hidden");
      return setStatus("⚠️ Önce ⚙️ Ayarlar'dan API Anahtarını girin.", true);
    }
    setStatus(`⏳ ${agencies.length} emlak ofisi ilanı Piyasa Radarı arşivine gönderiliyor...`);
    try {
      const payloadItems = agencies.map((x) => ({
        ...x,
        seller_type: x.seller_type || "Emlak Ofisi / Firma",
      }));
      const resp = await fetch(`${serverUrl}/api/fsbo-ingest`, {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Api-Key": cfg.apiKey },
        body: JSON.stringify({
          telegram_user_id: parseInt(cfg.telegramUserId || "0", 10) || 0,
          items: payloadItems,
        }),
      });
      const data = await resp.json();
      if (!resp.ok || !data.ok) {
        return setStatus(`❌ Hata: ${data.error || resp.status}`, true);
      }
      const parts = [];
      if (data.agency_added || data.added) parts.push(`${data.agency_added || data.added} ofis ilanı arşivlendi`);
      if (data.updated) parts.push(`${data.updated} fiyat/detay güncellendi`);
      if (data.skipped) parts.push(`${data.skipped} zaten güncel`);
      setStatus(`📊 Piyasa Arşivi: ${parts.join(", ") || "Tamamlandı"} (FSBO aramalarına karışmaz).`);
      await annotateArchiveStatus(allItems);
    } catch (err) {
      setStatus(`❌ Sunucuya ulaşılamadı: ${err.message}`, true);
    }
  });

  document.getElementById("btn-send").addEventListener("click", async () => {
    if (isMissingMode) return;
    const selected = getSelectedItems(false);
    if (!selected.length) return setStatus("Gönderilecek ilan seçilmedi.", true);
    const cfg = await chrome.storage.local.get(["serverUrl", "apiKey", "telegramUserId"]);
    const serverUrl = (cfg.serverUrl || DEFAULT_URL).replace(/\/+$/, "");
    if (!cfg.apiKey) {
      document.getElementById("settings-panel").classList.remove("hidden");
      return setStatus("⚠️ Önce ⚙️ Ayarlar'dan API Anahtarını girin.", true);
    }
    setStatus("⏳ Doğrudan FSBO'ya gönderiliyor...");
    try {
      const resp = await fetch(`${serverUrl}/api/fsbo-ingest`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Api-Key": cfg.apiKey,
        },
        body: JSON.stringify({
          telegram_user_id: parseInt(cfg.telegramUserId || "0", 10) || 0,
          items: selected,
        }),
      });
      const data = await resp.json();
      if (!resp.ok || !data.ok) {
        return setStatus(`❌ Hata: ${data.error || resp.status}`, true);
      }
      const parts = [];
      if (data.fsbo_added) parts.push(`${data.fsbo_added} yeni FSBO`);
      else if (data.added && !data.agency_added) parts.push(`${data.added} yeni FSBO`);
      if (data.agency_added) parts.push(`${data.agency_added} ofis arşivi`);
      if (data.updated) parts.push(`${data.updated} güncellendi`);
      if (data.skipped) parts.push(`${data.skipped} zaten güncel`);
      setStatus(`✅ ${parts.join(", ") || "Tamamlandı"}. Mini App / Bot'a bak!`);
      await annotateArchiveStatus(allItems);
    } catch (err) {
      setStatus(`❌ Sunucuya ulaşılamadı: ${err.message}`, true);
    }
  });
});
