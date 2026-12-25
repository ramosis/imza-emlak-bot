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

function isDetailTabUrl(url) {
  const u = (url || "").toLowerCase();
  if (u.includes("sahibinden.com/ilan/") || u.includes("sahibinden.com/listing/")) return true;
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

function passesFilter(item) {
  if (!isMissingMode && hideAgencies && (item.seller_type || "").toLowerCase().includes("emlak")) {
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

function renderList() {
  const box = document.getElementById("list-box");
  const visible = allItems.filter(passesFilter);
  document.getElementById("count-visible").textContent = String(visible.length);
  document.getElementById("btn-send").disabled = isMissingMode;
  box.innerHTML = "";

  if (!visible.length) {
    box.innerHTML = '<div class="empty">Bu sayfada uygun ilan bulunamadı.<br/>Sahibinden/Hepsiemlak arama listesinde FSBO toplayabilir veya açık ilan sekmelerinden detay/foto çekebilirsiniz.</div>';
    return;
  }

  visible.forEach((it, idx) => {
    const row = document.createElement("label");
    row.className = "item";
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
      it.missing_hint ? `⚠️ Eksik: ${it.missing_hint}` : "",
    ].filter(Boolean).join(" • ");
    row.innerHTML = `
      <input type="checkbox" class="item-chk" data-idx="${idx}" checked />
      <div class="item-body">
        <div class="item-title" title="${it.title.replace(/"/g, "&quot;")}">${it.title}</div>
        <div class="item-meta">
          <span class="item-price">${formatPrice(it.price)}</span>
          ${it.listing_date ? ` • ${it.listing_date}` : ""}
          ${it.location_text ? ` • ${it.location_text}` : ""}
        </div>
        ${contactBits ? `<div class="item-meta">${contactBits}</div>` : ""}
      </div>
      ${it.url ? `<button type="button" class="item-open" data-url="${it.url.replace(/"/g, "&quot;")}" title="Arka planda aç">🔗 Aç</button>` : ""}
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
    let tabs = await chrome.tabs.query({ currentWindow: true });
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

async function scanActiveTab() {
  isMissingMode = false;
  setStatus("");
  const box = document.getElementById("list-box");
  box.innerHTML = '<div class="empty">Aktif sekme taranıyor...</div>';
  try {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (!tab || !tab.id) {
      box.innerHTML = '<div class="empty">Aktif sekme bulunamadı.</div>';
      return;
    }
    const res = await chrome.scripting.executeScript({
      target: { tabId: tab.id },
      files: ["content_extractor.js"],
    });
    const payload = res && res[0] ? res[0].result : null;
    allItems = payload && Array.isArray(payload.items) ? payload.items : [];
    renderList();
  } catch (err) {
    box.innerHTML = `<div class="empty">Bu sayfa taranamıyor: ${err.message}</div>`;
  }
}

function getSelectedItems() {
  const visible = allItems.filter(passesFilter);
  const chosen = [];
  document.querySelectorAll(".item-chk").forEach((chk) => {
    if (chk.checked) {
      const idx = parseInt(chk.getAttribute("data-idx"), 10);
      if (visible[idx]) chosen.push(visible[idx]);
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
  // İlk kurulumda pasif detay yakalama varsayılan açık
  const passiveOn = cfg.passiveCapture === undefined ? true : Boolean(cfg.passiveCapture);
  document.getElementById("chk-passive").checked = passiveOn;
  document.getElementById("chk-close-after").checked = Boolean(cfg.closeAfterCollect);
}

async function syncOpenStateUI() {
  const { openCollectState } = await chrome.storage.local.get(["openCollectState"]);
  if (!openCollectState) return;
  const ageMs = Date.now() - (openCollectState.updatedAt || 0);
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
    if (area === "local" && changes.openCollectState) {
      syncOpenStateUI();
      refreshOpenTabsCount();
    }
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

  document.getElementById("btn-load-missing").addEventListener("click", async () => {
    const cfg = await chrome.storage.local.get(["serverUrl", "apiKey", "telegramUserId"]);
    const serverUrl = (cfg.serverUrl || DEFAULT_URL).replace(/\/+$/, "");
    if (!cfg.apiKey) {
      document.getElementById("settings-panel").classList.remove("hidden");
      return setStatus("⚠️ Önce ⚙️ Ayarlar'dan API Anahtarını girin.", true);
    }
    setStatus("⏳ Detayı / fotoğrafı eksik FSBO kayıtları çekiliyor...");
    try {
      const uid = encodeURIComponent(cfg.telegramUserId || "0");
      const resp = await fetch(`${serverUrl}/api/missing-detail-links?uid=${uid}`, {
        headers: { "X-Api-Key": cfg.apiKey },
      });
      const data = await resp.json();
      if (!resp.ok || !data.ok) {
        return setStatus(`❌ Hata: ${data.error || resp.status}`, true);
      }
      isMissingMode = true;
      allItems = Array.isArray(data.items) ? data.items : [];
      maxDaysFilter = "all";
      document.querySelectorAll(".chip").forEach((b) => {
        b.classList.toggle("active", b.getAttribute("data-days") === "all");
      });
      renderList();
      setStatus(
        allItems.length
          ? `📥 ${allItems.length} eksik FSBO yüklendi. "🔗 Aç" ile açtığınız sekmeler otomatik kaydedilir veya "🌐 Açık Sekmeleri Çek"e basın.`
          : "🎉 Detayı/fotoğrafı eksik açık FSBO kaydı kalmadı!"
      );
    } catch (err) {
      setStatus(`❌ Sunucuya ulaşılamadı: ${err.message}`, true);
    }
  });

  document.getElementById("btn-copy").addEventListener("click", async () => {
    const selected = getSelectedItems();
    if (!selected.length) return setStatus("Seçili ilan yok.", true);
    const urlsOnly = selected.map((x) => x.url).filter(Boolean).join("\n");
    await navigator.clipboard.writeText(urlsOnly);
    setStatus(`📋 ${selected.length} saf ilan linki panoya kopyalandı!`);
  });

  document.getElementById("btn-send").addEventListener("click", async () => {
    if (isMissingMode) return;
    const selected = getSelectedItems();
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
      if (data.added) parts.push(`${data.added} yeni FSBO`);
      if (data.updated) parts.push(`${data.updated} güncellendi`);
      if (data.skipped) parts.push(`${data.skipped} zaten güncel`);
      setStatus(`✅ ${parts.join(", ") || "Tamamlandı"}. Mini App / Bot FSBO'ya bak!`);
    } catch (err) {
      setStatus(`❌ Sunucuya ulaşılamadı: ${err.message}`, true);
    }
  });
});
