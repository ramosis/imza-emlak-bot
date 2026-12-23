const DEFAULT_URL = "http://34.74.169.214:8787";

const MONTHS_TR = {
  ocak: 0, subat: 1, "şubat": 1, mart: 2, nisan: 3, mayis: 4, "mayıs": 4,
  haziran: 5, temmuz: 6, agustos: 7, "ağustos": 7, eylul: 8, "eylül": 8,
  ekim: 9, kasim: 10, "kasım": 10, aralik: 11, "aralık": 11,
};

let allItems = [];
let maxDaysFilter = "all";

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

function passesDateFilter(item) {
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
  const visible = allItems.filter(passesDateFilter);
  document.getElementById("count-visible").textContent = String(visible.length);
  box.innerHTML = "";

  if (!visible.length) {
    box.innerHTML = '<div class="empty">Bu sayfada uygun ilan bulunamadı.<br/>Sahibinden veya Hepsiemlak arama listesi ya da ilan detay sayfası açıkken deneyin.</div>';
    return;
  }

  visible.forEach((it, idx) => {
    const row = document.createElement("label");
    row.className = "item";
    const contactBits = [
      it.advertiser_name ? `👤 ${it.advertiser_name}` : "",
      it.advertiser_phone ? `📞 ${it.advertiser_phone}` : "",
      it.seller_type ? `🏷 ${it.seller_type}` : "",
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
    `;
    box.appendChild(row);
  });
}

async function scanActiveTab() {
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
  const visible = allItems.filter(passesDateFilter);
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
  const cfg = await chrome.storage.local.get(["serverUrl", "apiKey", "telegramUserId"]);
  document.getElementById("cfg-url").value = cfg.serverUrl || DEFAULT_URL;
  document.getElementById("cfg-key").value = cfg.apiKey || "";
  document.getElementById("cfg-uid").value = cfg.telegramUserId || "";
}

async function syncBatchUI() {
  const { batchState } = await chrome.storage.local.get(["batchState"]);
  const stopBtn = document.getElementById("btn-stop");
  const batchBtn = document.getElementById("btn-batch-5");
  if (!batchState) return;
  const ageMs = Date.now() - (batchState.updatedAt || 0);
  if (batchState.running && ageMs < 120000) {
    stopBtn.classList.remove("hidden");
    batchBtn.disabled = true;
    setStatus(batchState.message || "⏳ İşleniyor...", false);
  } else {
    if (batchState.running) {
      await chrome.storage.local.set({ batchState: { ...batchState, running: false, updatedAt: Date.now() } });
    }
    stopBtn.classList.add("hidden");
    batchBtn.disabled = false;
    if (batchState.message && ageMs < 120000) {
      setStatus(batchState.message, Boolean(batchState.isError));
    }
  }
}

document.addEventListener("DOMContentLoaded", async () => {
  await loadSettings();
  await scanActiveTab();
  await syncBatchUI();

  chrome.storage.onChanged.addListener((changes, area) => {
    if (area === "local" && changes.batchState) {
      syncBatchUI();
    }
  });

  document.getElementById("btn-batch-5").addEventListener("click", async () => {
    const selected = getSelectedItems();
    if (!selected.length) return setStatus("Detay çekmek için en az 1 ilan seçin.", true);
    const cfg = await chrome.storage.local.get(["apiKey"]);
    if (!cfg.apiKey) {
      document.getElementById("settings-panel").classList.remove("hidden");
      return setStatus("⚠️ Önce ⚙️ Ayarlar'dan API Anahtarını girin.", true);
    }
    chrome.runtime.sendMessage({ type: "START_BATCH_COLLECT", items: selected });
    setStatus(`⏳ ${selected.length} ilan 5'erli paketler halinde taranıyor (popup kapansa da devam eder)...`);
  });

  document.getElementById("btn-stop").addEventListener("click", async () => {
    chrome.runtime.sendMessage({ type: "STOP_BATCH_COLLECT" });
    await chrome.storage.local.set({
      batchState: { running: false, message: "⏹ Durduruldu.", isError: false, updatedAt: Date.now() },
    });
    setStatus("⏹ Durduruldu.");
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

  document.getElementById("btn-rescan").addEventListener("click", scanActiveTab);

  document.getElementById("btn-copy").addEventListener("click", async () => {
    const selected = getSelectedItems();
    if (!selected.length) return setStatus("Seçili ilan yok.", true);
    const text = selected.map((x) => {
      const c = [x.advertiser_name, x.advertiser_phone, x.seller_type].filter(Boolean).join(" | ");
      return `${x.title} — ${formatPrice(x.price)}${c ? `\n${c}` : ""}\n${x.url}`;
    }).join("\n\n");
    await navigator.clipboard.writeText(text);
    setStatus(`📋 ${selected.length} ilan panoya kopyalandı!`);
  });

  document.getElementById("btn-send").addEventListener("click", async () => {
    const selected = getSelectedItems();
    if (!selected.length) return setStatus("Gönderilecek ilan seçilmedi.", true);
    const cfg = await chrome.storage.local.get(["serverUrl", "apiKey", "telegramUserId"]);
    const serverUrl = (cfg.serverUrl || DEFAULT_URL).replace(/\/+$/, "");
    if (!cfg.apiKey) {
      document.getElementById("settings-panel").classList.remove("hidden");
      return setStatus("⚠️ Önce ⚙️ Ayarlar'dan API Anahtarını girin.", true);
    }
    setStatus("⏳ Bota gönderiliyor...");
    try {
      const resp = await fetch(`${serverUrl}/api/review-listings`, {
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
      if (data.added) parts.push(`${data.added} yeni eklendi`);
      if (data.updated) parts.push(`${data.updated} güncellendi`);
      if (data.skipped) parts.push(`${data.skipped} mükerrer atlandı`);
      setStatus(`✅ ${parts.join(", ") || "Tamamlandı"}. Telegram'a bak!`);
    } catch (err) {
      setStatus(`❌ Sunucuya ulaşılamadı: ${err.message}`, true);
    }
  });
});
