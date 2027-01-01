const DEFAULT_URL = "http://34.74.169.214:8787";
const PASSIVE_TTL_MS = 2 * 60 * 1000;
const LIST_PASSIVE_TTL_MS = 45 * 1000;
const recentPassiveUrls = new Map();
const recentListUrls = new Map();
const inFlightUrls = new Set();
const batchTargetUrls = new Set();
let batchCancelled = false;
let listScanRunning = false;

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function normTabUrl(url) {
  return String(url || "").split("?")[0].replace(/\/+$/, "");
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

function isListTabUrl(url) {
  if (!url || isDetailTabUrl(url)) return false;
  const u = url.toLowerCase();
  if (u.includes("sahibinden.com/")) {
    if (u.includes("/giris") || u.includes("/login") || u.includes("/bana-ozel")) return false;
    return /sahibinden\.com\/(?:emlak|satilik|kiralik|gunluk-kiralik|devren|kat-karsiligi|konut|is-yeri|arsa|tarla|bina|villa|daire)/.test(u);
  }
  if (u.includes("hepsiemlak.com/")) {
    return /hepsiemlak\.com\/.+(?:satilik|kiralik)/.test(u);
  }
  return false;
}

function enableSidePanel() {
  try {
    if (chrome.sidePanel && chrome.sidePanel.setPanelBehavior) {
      chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true }).catch(() => {});
    }
  } catch {
    // ignore on older Chrome
  }
}

enableSidePanel();
chrome.runtime.onInstalled.addListener(enableSidePanel);
chrome.runtime.onStartup.addListener(enableSidePanel);

chrome.action.onClicked.addListener(async (tab) => {
  try {
    if (chrome.sidePanel && chrome.sidePanel.open && tab && tab.windowId) {
      await chrome.sidePanel.open({ windowId: tab.windowId });
      return;
    }
  } catch {
    // fallback below
  }
  chrome.tabs.create({ url: chrome.runtime.getURL("popup.html") });
});

async function setOpenState(patch) {
  await chrome.storage.local.set({
    openCollectState: { ...patch, updatedAt: Date.now() },
  });
}

async function markUrlSynced(item, fallbackUrl = "") {
  const urls = [];
  const u1 = normTabUrl(item && item.url ? item.url : fallbackUrl);
  const u2 = normTabUrl(fallbackUrl);
  if (u1) urls.push(u1);
  if (u2 && u2 !== u1) urls.push(u2);
  if (!urls.length && !(item && item.external_id)) return;
  const st = await chrome.storage.local.get(["syncedMap"]);
  const syncedMap = st.syncedMap || {};
  const entry = {
    ts: Date.now(),
    external_id: (item && item.external_id) || "",
    has_detail: Boolean(item && item.is_detail),
    inactive: Boolean(item && item.is_inactive),
  };
  for (const u of urls) syncedMap[u] = entry;
  if (item && item.external_id) syncedMap[`id:${item.external_id}`] = entry;
  // Eski kayıtları şişmemesi için kırp
  const keys = Object.keys(syncedMap);
  if (keys.length > 400) {
    keys.sort((a, b) => (syncedMap[a].ts || 0) - (syncedMap[b].ts || 0));
    for (const k of keys.slice(0, keys.length - 300)) delete syncedMap[k];
  }
  await chrome.storage.local.set({ syncedMap });
}

async function waitForTabReady(tabId, maxWaitMs = 8000) {
  try {
    const t = await chrome.tabs.get(tabId);
    if (!t || t.status === "complete") return true;
  } catch {
    return false;
  }
  return new Promise((resolve) => {
    let done = false;
    const finish = (ok) => {
      if (done) return;
      done = true;
      chrome.tabs.onUpdated.removeListener(onUpd);
      clearTimeout(timer);
      resolve(ok);
    };
    const onUpd = (updatedId, info) => {
      if (updatedId === tabId && info.status === "complete") finish(true);
    };
    const timer = setTimeout(() => finish(true), maxWaitMs);
    chrome.tabs.onUpdated.addListener(onUpd);
  });
}

async function checkAntiBotGate(tabId) {
  try {
    const res = await chrome.scripting.executeScript({
      target: { tabId },
      func: () => {
        const title = (document.title || "").toLowerCase();
        const bodyTxt = (document.body ? document.body.innerText : "").slice(0, 2000).toLowerCase();
        const blockedWords = [
          "olağandışı",
          "robot değilim",
          "güvenlik doğrulaması",
          "just a moment",
          "attention required",
          "verify you are human",
          "captcha",
          "turnstile",
        ];
        return blockedWords.some((w) => title.includes(w) || bodyTxt.includes(w));
      },
    });
    return Boolean(res && res[0] && res[0].result);
  } catch {
    return false;
  }
}

async function extractTabReadOnly(tabId, retryIfIncomplete = true) {
  await waitForTabReady(tabId, 7500);
  const runExtract = async () => {
    const isBlocked = await checkAntiBotGate(tabId);
    if (isBlocked) return { blocked: true, item: null };
    const extRes = await chrome.scripting.executeScript({
      target: { tabId },
      files: ["content_extractor.js"],
    });
    const payload = extRes && extRes[0] ? extRes[0].result : null;
    const item = payload && payload.items && payload.items[0] ? payload.items[0] : null;
    const isPageUnavailable = Boolean(payload && payload.isPageUnavailable);
    return { blocked: false, item, isPageUnavailable };
  };

  let res = await runExtract();
  if (
    retryIfIncomplete &&
    !res.blocked &&
    res.item &&
    res.item.is_detail &&
    !res.item.advertiser_phone &&
    (!res.item.photo_urls || res.item.photo_urls.length <= 1) &&
    !res.item.net_sqm
  ) {
    await sleep(1800);
    const second = await runExtract();
    if (!second.blocked && second.item) res = second;
  }
  return res;
}

async function postFsboItems(items) {
  const cfg = await chrome.storage.local.get(["serverUrl", "apiKey", "telegramUserId"]);
  const serverUrl = (cfg.serverUrl || DEFAULT_URL).replace(/\/+$/, "");
  if (!cfg.apiKey) {
    return { ok: false, error: "Önce Ayarlar'dan API Anahtarını girin." };
  }
  const resp = await fetch(`${serverUrl}/api/fsbo-ingest`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-Api-Key": cfg.apiKey,
    },
    body: JSON.stringify({
      telegram_user_id: parseInt(cfg.telegramUserId || "0", 10) || 0,
      items,
    }),
  });
  const data = await resp.json();
  if (!resp.ok || !data.ok) {
    return { ok: false, error: data.error || String(resp.status) };
  }
  return { ok: true, data };
}

async function captureAndSyncTab(tabId, rawUrl, closeAfter = false) {
  const keyUrl = normTabUrl(rawUrl);
  if (!keyUrl || inFlightUrls.has(keyUrl)) return { ok: false, skippedInFlight: true };
  inFlightUrls.add(keyUrl);
  try {
    const res = await extractTabReadOnly(tabId, true);
    if (res.blocked) return { ok: false, blocked: true };
    const liveTab = await chrome.tabs.get(tabId).catch(() => null);
    const liveUrl = (liveTab && liveTab.url ? liveTab.url : "").toLowerCase();
    const redirectedFromDetail =
      keyUrl.toLowerCase().includes("/ilan/") &&
      liveUrl.includes("sahibinden.com/") &&
      !liveUrl.includes("/ilan/") &&
      !liveUrl.includes("/listing/") &&
      !liveUrl.includes("/giris") &&
      !liveUrl.includes("/login");
    let itemToSend = res.item;
    if ((res.isPageUnavailable || redirectedFromDetail) && (!itemToSend || !itemToSend.is_inactive)) {
      const mOrig = keyUrl.match(/-(\d{7,12})(?:\/|$)/);
      itemToSend = {
        is_detail: true,
        is_inactive: true,
        url: keyUrl,
        portal: keyUrl.includes("hepsiemlak.com") ? "hepsiemlak" : "sahibinden",
        external_id: mOrig ? mOrig[1] : "",
        seller_type: "Yayında Değil",
      };
    } else if (itemToSend && itemToSend.is_inactive && !itemToSend.external_id) {
      const mOrig = keyUrl.match(/-(\d{7,12})(?:\/|$)/);
      if (mOrig) itemToSend.external_id = mOrig[1];
      if (!itemToSend.url || !itemToSend.url.includes("/ilan/")) itemToSend.url = keyUrl;
    }
    if (!itemToSend) return { ok: false };
    const up = await postFsboItems([itemToSend]);
    if (!up.ok) return { ok: false, error: up.error };
    recentPassiveUrls.set(keyUrl, Date.now());
    await markUrlSynced(itemToSend, keyUrl);
    if (closeAfter) {
      await sleep(900);
      try {
        await chrome.tabs.remove(tabId);
      } catch {
        // kullanıcı kapatmış olabilir
      }
    }
    return { ok: true, item: itemToSend, data: up.data };
  } finally {
    inFlightUrls.delete(keyUrl);
  }
}

async function collectOpenDetailTabs(closeAfter) {
  try {
    let tabs = await chrome.tabs.query({ lastFocusedWindow: true });
    let detailTabs = tabs.filter((t) => t.id && isDetailTabUrl(t.url));
    if (!detailTabs.length) {
      tabs = await chrome.tabs.query({});
      detailTabs = tabs.filter((t) => t.id && isDetailTabUrl(t.url));
    }
    if (!detailTabs.length) {
      await setOpenState({ message: "Açık ilan sekmesi bulunamadı.", isError: true });
      return { ok: false };
    }

    const collected = [];
    const processedTabIds = [];
    let blockedCount = 0;

    for (const tab of detailTabs) {
      try {
        const res = await extractTabReadOnly(tab.id, true);
        if (res.blocked) {
          blockedCount++;
          continue;
        }
        if (res.item) {
          collected.push(res.item);
          processedTabIds.push(tab.id);
        }
      } catch {
        // tek bir okunamayan sekmeyi atla
      }
    }

    if (!collected.length) {
      const msg = blockedCount
        ? "⚠️ Açık sekmelerde doğrulama sayfası var; veri okunamadı."
        : "Açık sekmelerden ilan verisi okunamadı.";
      await setOpenState({ message: msg, isError: true });
      return { ok: false };
    }

    const up = await postFsboItems(collected);
    if (!up.ok) {
      await setOpenState({ message: `❌ Gönderim hatası: ${up.error}`, isError: true });
      return { ok: false };
    }

    for (const it of collected) {
      await markUrlSynced(it, it.url);
    }

    if (closeAfter && processedTabIds.length) {
      try {
        await chrome.tabs.remove(processedTabIds);
      } catch {
        // kullanıcı kapatmış olabilir
      }
    }

    const d = up.data;
    const parts = [];
    if (d.added) parts.push(`${d.added} yeni`);
    if (d.updated) parts.push(`${d.updated} güncellendi`);
    if (d.skipped) parts.push(`${d.skipped} zaten güncel`);
    await setOpenState({
      message: `✅ ${collected.length} açık sekme FSBO'ya işlendi (${parts.join(", ") || "tamam"}).`,
      isError: false,
    });
    return { ok: true, data: d };
  } catch (err) {
    await setOpenState({ message: `❌ Hata: ${err.message}`, isError: true });
    return { ok: false, error: err.message };
  }
}

async function openBatchTabs(urls, closeAfter, remainingAfter = 0, safeAllMode = false) {
  batchCancelled = false;
  const maxCap = safeAllMode ? 60 : 10;
  const list = Array.from(new Set((urls || []).map(normTabUrl).filter(Boolean))).slice(0, maxCap);
  if (!list.length) {
    await setOpenState({ batchRunning: false, message: "Açılacak eksik ilan bulunamadı.", isError: true });
    return { ok: false };
  }

  // Korumalı "Hepsini Çek" modu: tek tek aç -> oku -> kapat + her 10 ilanda 12-18sn anti-bot molası
  if (safeAllMode || list.length > 10) {
    let syncedCount = 0;
    let inactiveCount = 0;
    let blockedHit = false;
    await setOpenState({
      batchRunning: true,
      message: `🛡️ Korumalı çekim başladı (0/${list.length}) — her 10 ilanda otomatik mola...`,
      isError: false,
    });

    for (let i = 0; i < list.length; i++) {
      if (batchCancelled) break;
      const u = list[i];
      batchTargetUrls.add(u);
      let tabId = null;
      try {
        const created = await chrome.tabs.create({ url: u, active: false });
        tabId = created && created.id ? created.id : null;
      } catch {
        batchTargetUrls.delete(u);
        continue;
      }
      if (!tabId) {
        batchTargetUrls.delete(u);
        continue;
      }

      const done = await captureAndSyncTab(tabId, u, Boolean(closeAfter));
      batchTargetUrls.delete(u);
      if (done.blocked) {
        blockedHit = true;
        break;
      }
      if (done.ok) {
        syncedCount++;
        if (done.item && done.item.is_inactive) inactiveCount++;
      } else if (done.skippedInFlight) {
        await sleep(2200);
        syncedCount++;
      }

      await setOpenState({
        batchRunning: true,
        message: `🛡️ Korumalı çekim (${i + 1}/${list.length}) • ✅ ${syncedCount} işlendi${inactiveCount ? ` (${inactiveCount} kalkmış)` : ""}`,
        isError: false,
      });

      if (i + 1 < list.length && !batchCancelled) {
        if ((i + 1) % 10 === 0) {
          const coolSec = 12 + Math.floor(Math.random() * 7);
          await setOpenState({
            batchRunning: true,
            message: `☕ Anti-bot molası (${i + 1}/${list.length} tamam) — ${coolSec} sn bekleniyor...`,
            isError: false,
          });
          for (let s = 0; s < coolSec && !batchCancelled; s++) {
            await sleep(1000);
          }
        } else {
          const jitterMs = 2200 + Math.floor(Math.random() * 2000);
          await sleep(jitterMs);
        }
      }
    }

    if (blockedHit) {
      await setOpenState({
        batchRunning: false,
        message: `⚠️ Doğrulama ekranı algılandı; güvenli durduruldu (${syncedCount}/${list.length} tamamlandı).`,
        isError: true,
      });
      return { ok: false, blocked: true };
    }
    if (batchCancelled) {
      await setOpenState({
        batchRunning: false,
        message: `⏹ Durduruldu (${syncedCount}/${list.length} ilan işlendi).`,
        isError: false,
      });
      return { ok: true, stopped: true };
    }
    const remNote = remainingAfter > 0 ? ` • Kalan ${remainingAfter} ilan için tekrar basabilirsiniz.` : "";
    await setOpenState({
      batchRunning: false,
      message: `✅ Korumalı çekim tamamlandı: ${syncedCount}/${list.length} ilan${inactiveCount ? ` (${inactiveCount} yayında değil)` : ""}${remNote}`,
      isError: false,
    });
    return { ok: true, syncedCount, inactiveCount };
  }

  let opened = 0;
  let blockedHit = false;
  const openedTabInfos = [];
  await setOpenState({
    batchRunning: true,
    message: `🚀 ${list.length} eksik ilan kontrollü şekilde açılıyor (0/${list.length})...`,
    isError: false,
  });

  for (let i = 0; i < list.length; i++) {
    if (batchCancelled) break;
    // Halihazırda açık sekmelerde doğrulama çıktıysa dur
    const curTabs = await chrome.tabs.query({});
    for (const ot of curTabs) {
      if (ot.id && isDetailTabUrl(ot.url)) {
        if (await checkAntiBotGate(ot.id)) {
          blockedHit = true;
          break;
        }
      }
    }
    if (blockedHit) break;

    const u = list[i];
    batchTargetUrls.add(u);
    try {
      const created = await chrome.tabs.create({ url: u, active: false });
      opened++;
      if (created && created.id) openedTabInfos.push({ id: created.id, url: u });
      await setOpenState({
        batchRunning: true,
        message: `🚀 Açılıyor (${opened}/${list.length})... Sekmeler yüklendikçe FSBO otomatik güncellenir.`,
        isError: false,
      });
    } catch {
      batchTargetUrls.delete(u);
    }

    if (i + 1 < list.length && !batchCancelled) {
      const jitterMs = 1700 + Math.floor(Math.random() * 1800);
      await sleep(jitterMs);
    }
  }

  if (blockedHit) {
    await setOpenState({
      batchRunning: false,
      message: "⚠️ Doğrulama ekranı algılandı; toplu açma güvenli şekilde durduruldu. Sayfayı doğrulayıp devam edin.",
      isError: true,
    });
    return { ok: false, blocked: true };
  }

  if (batchCancelled) {
    await setOpenState({ batchRunning: false, message: `⏹ Durduruldu (${opened} sekme açıldı).`, isError: false });
    return { ok: true, stopped: true };
  }

  // Açılan sekmelerin onUpdated ile yakalanmasını bekle, yakalanmayan varsa tek seferde tamamla
  let syncedCount = 0;
  let inactiveCount = 0;
  for (const info of openedTabInfos) {
    try {
      const done = await captureAndSyncTab(info.id, info.url, Boolean(closeAfter));
      if (done.ok) {
        syncedCount++;
        if (done.item && done.item.is_inactive) inactiveCount++;
      } else if (done.blocked) blockedHit = true;
      else if (done.skippedInFlight) {
        await sleep(2500);
        syncedCount++;
      }
    } catch {
      // ignore closed tab
    } finally {
      batchTargetUrls.delete(info.url);
    }
  }

  if (blockedHit) {
    await setOpenState({
      batchRunning: false,
      message: "⚠️ Bazı sekmelerde doğrulama istendi; kalanlar atlandı.",
      isError: true,
    });
    return { ok: false, blocked: true };
  }

  const extraNote = inactiveCount ? ` (${inactiveCount} yayından kalkmış)` : "";
  const remNote = remainingAfter > 0
    ? ` Kalan eksik: ${remainingAfter} (devam için tekrar basın).`
    : " 🎉 Bu listede eksik kalmadı!";
  await setOpenState({
    batchRunning: false,
    message: `✅ ${syncedCount}/${opened} detay çekilip${closeAfter ? " kapatıldı" : " kaydedildi"}${extraNote}.${remNote}`,
    isError: false,
  });
  return { ok: true, opened, syncedCount };
}

async function scanListPagesGuarded(tabId, maxPages = 5) {
  batchCancelled = false;
  listScanRunning = true;
  const pageLimit = Math.max(1, Math.min(10, parseInt(maxPages || "5", 10) || 5));
  let totalAdded = 0;
  let totalAgency = 0;
  let totalUpdated = 0;
  let pagesDone = 0;
  let blockedHit = false;
  let stoppedReason = "";

  try {
    await setOpenState({
      batchRunning: true,
      message: `🛡️ Korumalı liste tarama başladı (0/${pageLimit} sayfa)...`,
      isError: false,
    });

    for (let p = 0; p < pageLimit; p++) {
      if (batchCancelled) {
        stoppedReason = "⏹ Kullanıcı tarafından durduruldu";
        break;
      }
      const tab = await chrome.tabs.get(tabId).catch(() => null);
      if (!tab || !tab.url) {
        stoppedReason = "⚠️ Aktif sekme kapatıldı";
        break;
      }
      const lowUrl = tab.url.toLowerCase();
      if (lowUrl.includes("/giris") || lowUrl.includes("/login")) {
        blockedHit = true;
        stoppedReason = "⚠️ Giriş ekranı algılandı; tarama durduruldu";
        break;
      }

      await waitForTabReady(tabId, 10000);
      await sleep(1600);
      if (await checkAntiBotGate(tabId)) {
        blockedHit = true;
        stoppedReason = "⚠️ Doğrulama ekranı algılandı; güvenli durduruldu. Doğrulayıp kendiniz devam edin";
        break;
      }

      const extRes = await chrome.scripting.executeScript({
        target: { tabId },
        files: ["content_extractor.js"],
      });
      const payload = extRes && extRes[0] ? extRes[0].result : null;
      const items = payload && Array.isArray(payload.items) ? payload.items : [];
      if (!items.length) {
        stoppedReason = "ℹ️ Bu sayfada ilan bulunamadı";
        break;
      }

      const listKey = String(tab.url).split("#")[0];
      recentListUrls.set(listKey, Date.now());
      const st = await chrome.storage.local.get(["syncedMap"]);
      const updatedMap = { ...(st.syncedMap || {}) };
      const toSend = items.filter((it) => {
        const u = normTabUrl(it.url);
        const hit = (u && updatedMap[u]) || (it.external_id && updatedMap[`id:${it.external_id}`]);
        if (!hit) return true;
        if (hit.ts && (Date.now() - hit.ts) < 6 * 3600 * 1000 && Number(hit.price || 0) === Number(it.price || 0)) {
          return false;
        }
        return true;
      });

      if (toSend.length) {
        const up = await postFsboItems(toSend);
        if (!up.ok) {
          stoppedReason = `❌ Gönderim hatası: ${up.error}`;
          break;
        }
        const d = up.data || {};
        totalAdded += Number(d.fsbo_added || 0);
        totalAgency += Number(d.agency_added || 0);
        totalUpdated += Number(d.updated || 0);
        for (const it of toSend) {
          const u = normTabUrl(it.url);
          const entry = {
            ts: Date.now(),
            external_id: it.external_id || "",
            has_detail: Boolean((u && updatedMap[u]?.has_detail) || false),
            inactive: false,
            price: Number(it.price || 0),
          };
          if (u) updatedMap[u] = entry;
          if (it.external_id) updatedMap[`id:${it.external_id}`] = entry;
        }
        await chrome.storage.local.set({ syncedMap: updatedMap, lastScanAt: Date.now() });
      }

      pagesDone++;
      await setOpenState({
        batchRunning: true,
        message: `🛡️ Sayfa ${pagesDone}/${pageLimit} • +${totalAdded} FSBO • +${totalAgency} ofis • ${totalUpdated} fiyat/güncelleme`,
        isError: false,
      });

      if (p + 1 >= pageLimit || batchCancelled) {
        if (batchCancelled) stoppedReason = "⏹ Kullanıcı tarafından durduruldu";
        break;
      }

      const nextRes = await chrome.scripting.executeScript({
        target: { tabId },
        func: () => {
          const el = document.querySelector("a.prevNextBut[title='Sonraki'], a[rel='next'], .pageNavigator a.prevNextBut:last-child");
          return el && el.href ? el.href : "";
        },
      });
      const nextUrl = nextRes && nextRes[0] ? nextRes[0].result : "";
      if (!nextUrl) {
        stoppedReason = "ℹ️ Son sayfaya ulaşıldı";
        break;
      }

      if ((p + 1) % 5 === 0) {
        const restSec = 15 + Math.floor(Math.random() * 8);
        await setOpenState({
          batchRunning: true,
          message: `☕ Koruma molası (${pagesDone}/${pageLimit} tamam) — ${restSec} sn bekleniyor...`,
          isError: false,
        });
        for (let s = 0; s < restSec && !batchCancelled; s++) await sleep(1000);
      } else {
        const waitMs = 4000 + Math.floor(Math.random() * 4000);
        for (let ms = 0; ms < waitMs && !batchCancelled; ms += 500) await sleep(500);
      }
      if (batchCancelled) {
        stoppedReason = "⏹ Kullanıcı tarafından durduruldu";
        break;
      }

      await chrome.tabs.update(tabId, { url: nextUrl });
      await sleep(800);
    }

    const summary = `(${pagesDone}/${pageLimit} sayfa • +${totalAdded} FSBO • +${totalAgency} ofis • ${totalUpdated} güncelleme)`;
    await setOpenState({
      batchRunning: false,
      message: stoppedReason ? `${stoppedReason} ${summary}` : `✅ Korumalı liste tarama bitti ${summary}`,
      isError: blockedHit,
    });
    return { ok: !blockedHit, pagesDone, totalAdded, totalAgency, totalUpdated };
  } finally {
    listScanRunning = false;
  }
}

async function closeAllDetailTabs() {
  const tabs = await chrome.tabs.query({});
  const ids = tabs.filter((t) => t.id && isDetailTabUrl(t.url)).map((t) => t.id);
  if (ids.length) {
    try {
      await chrome.tabs.remove(ids);
    } catch {
      // ignore
    }
  }
  await setOpenState({
    batchRunning: false,
    message: ids.length ? `🧹 ${ids.length} açık ilan sekmesi kapatıldı.` : "Kapatılacak açık ilan sekmesi yok.",
    isError: false,
  });
  return { ok: true, closed: ids.length };
}

chrome.tabs.onUpdated.addListener(async (tabId, changeInfo, tab) => {
  if (changeInfo.status !== "complete" || !tab || !tab.url) return;

  if (isDetailTabUrl(tab.url)) {
    const cfg = await chrome.storage.local.get(["passiveCapture", "apiKey", "closeAfterCollect"]);
    if (!cfg.apiKey) return;

    const keyUrl = normTabUrl(tab.url);
    const isBatchTarget = batchTargetUrls.has(keyUrl);
    if (cfg.passiveCapture === false && !isBatchTarget) return;

    const lastAt = recentPassiveUrls.get(keyUrl) || 0;
    if (Date.now() - lastAt < PASSIVE_TTL_MS) return;

    await sleep(2200);
    const res = await captureAndSyncTab(tabId, keyUrl, Boolean(cfg.closeAfterCollect && isBatchTarget));
    if (res.ok && res.data && (res.data.added || res.data.updated) && !isBatchTarget) {
      await setOpenState({
        batchRunning: false,
        message: `🟢 FSBO otomatik güncellendi (${res.data.added ? "yeni kayıt" : "detay & foto eklendi"}).`,
        isError: false,
      });
    }
    return;
  }

  if (isListTabUrl(tab.url)) {
    if (listScanRunning) return;
    const cfg = await chrome.storage.local.get(["passiveListCapture", "apiKey", "syncedMap"]);
    if (!cfg.apiKey || cfg.passiveListCapture === false) return;
    const listKey = String(tab.url).split("#")[0];
    const lastListAt = recentListUrls.get(listKey) || 0;
    if (Date.now() - lastListAt < LIST_PASSIVE_TTL_MS) return;
    if (inFlightUrls.has(listKey)) return;
    inFlightUrls.add(listKey);
    try {
      await sleep(1600);
      const blocked = await checkAntiBotGate(tabId);
      if (blocked) return;
      const extRes = await chrome.scripting.executeScript({
        target: { tabId },
        files: ["content_extractor.js"],
      });
      const payload = extRes && extRes[0] ? extRes[0].result : null;
      const items = payload && Array.isArray(payload.items) ? payload.items : [];
      if (!items.length) return;

      recentListUrls.set(listKey, Date.now());
      const sMap = cfg.syncedMap || {};
      const toSend = items.filter((it) => {
        const u = normTabUrl(it.url);
        const hit = (u && sMap[u]) || (it.external_id && sMap[`id:${it.external_id}`]);
        if (!hit) return true;
        if (hit.ts && (Date.now() - hit.ts) < 6 * 3600 * 1000 && Number(hit.price || 0) === Number(it.price || 0)) {
          return false;
        }
        return true;
      });
      if (!toSend.length) return;

      const up = await postFsboItems(toSend);
      if (!up.ok) return;
      const updatedMap = { ...(cfg.syncedMap || {}) };
      for (const it of toSend) {
        const u = normTabUrl(it.url);
        const entry = {
          ts: Date.now(),
          external_id: it.external_id || "",
          has_detail: Boolean((u && updatedMap[u]?.has_detail) || false),
          inactive: false,
          price: Number(it.price || 0),
        };
        if (u) updatedMap[u] = entry;
        if (it.external_id) updatedMap[`id:${it.external_id}`] = entry;
      }
      await chrome.storage.local.set({
        syncedMap: updatedMap,
        lastScanAt: Date.now(),
      });
      const d = up.data || {};
      const parts = [];
      if (d.fsbo_added) parts.push(`${d.fsbo_added} yeni FSBO`);
      if (d.agency_added) parts.push(`${d.agency_added} ofis`);
      if (d.updated) parts.push(`${d.updated} fiyat/güncelleme`);
      if (parts.length) {
        await setOpenState({
          batchRunning: false,
          message: `🟢 Liste otomatik kaydedildi: ${parts.join(", ")}.`,
          isError: false,
        });
      }
    } catch {
      // sessizce geç
    } finally {
      inFlightUrls.delete(listKey);
    }
  }
});

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (!msg || !msg.type) return false;
  if (msg.type === "COLLECT_OPEN_TABS") {
    collectOpenDetailTabs(Boolean(msg.closeAfter)).then((r) => sendResponse(r));
    return true;
  }
  if (msg.type === "OPEN_BATCH_TABS") {
    openBatchTabs(
      msg.urls || [],
      Boolean(msg.closeAfter),
      parseInt(msg.remainingAfter || "0", 10) || 0,
      Boolean(msg.safeAllMode)
    ).then((r) => sendResponse(r));
    return true;
  }
  if (msg.type === "SCAN_LIST_PAGES_GUARDED") {
    scanListPagesGuarded(msg.tabId, msg.maxPages).then((r) => sendResponse(r));
    return true;
  }
  if (msg.type === "STOP_BATCH_TABS") {
    batchCancelled = true;
    sendResponse({ ok: true });
    return false;
  }
  if (msg.type === "CLOSE_DETAIL_TABS") {
    closeAllDetailTabs().then((r) => sendResponse(r));
    return true;
  }
  return false;
});
