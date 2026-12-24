const DEFAULT_URL = "http://34.74.169.214:8787";
const CHUNK_SIZE = 5;
const READ_MIN_MS = 3500;
const READ_MAX_MS = 6500;
const GAP_MIN_MS = 6000;
const GAP_MAX_MS = 11000;
const CHUNK_PAUSE_MS = 22000;

let stopRequested = false;

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const randBetween = (minMs, maxMs) => minMs + Math.floor(Math.random() * (maxMs - minMs));
const randDelay = () => randBetween(GAP_MIN_MS, GAP_MAX_MS);

async function setRunState(patch) {
  const cur = await chrome.storage.local.get(["batchState"]);
  const next = { ...(cur.batchState || {}), ...patch, updatedAt: Date.now() };
  await chrome.storage.local.set({ batchState: next });
}

async function waitForTabComplete(tabId, timeoutMs = 20000) {
  try {
    const t = await chrome.tabs.get(tabId);
    if (t && t.status === "complete") {
      await sleep(800);
      return true;
    }
  } catch {
    return false;
  }
  return new Promise((resolve) => {
    let done = false;
    const timer = setTimeout(() => {
      if (!done) {
        done = true;
        chrome.tabs.onUpdated.removeListener(listener);
        resolve(false);
      }
    }, timeoutMs);

    function listener(updatedId, info) {
      if (updatedId === tabId && info.status === "complete" && !done) {
        done = true;
        clearTimeout(timer);
        chrome.tabs.onUpdated.removeListener(listener);
        resolve(true);
      }
    }
    chrome.tabs.onUpdated.addListener(listener);
  });
}

async function navigateAndWait(tabId, url, timeoutMs = 20000) {
  let sawLoading = false;
  let done = false;
  return new Promise((resolve) => {
    const timer = setTimeout(() => {
      if (!done) {
        done = true;
        chrome.tabs.onUpdated.removeListener(listener);
        resolve(false);
      }
    }, timeoutMs);

    function listener(updatedId, info) {
      if (updatedId !== tabId) return;
      if (info.status === "loading") sawLoading = true;
      if (info.status === "complete" && sawLoading && !done) {
        done = true;
        clearTimeout(timer);
        chrome.tabs.onUpdated.removeListener(listener);
        resolve(true);
      }
    }
    chrome.tabs.onUpdated.addListener(listener);
    chrome.tabs.update(tabId, { url }).catch(() => {});
  });
}

async function checkAntiBotGate(tabId) {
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
}

async function runBatchCollect(items) {
  stopRequested = false;
  const allItems = items || [];
  if (!allItems.length) {
    await setRunState({ running: false, message: "Seçili ilan yok.", isError: true });
    return;
  }

  const cfg = await chrome.storage.local.get(["serverUrl", "apiKey", "telegramUserId"]);
  const serverUrl = (cfg.serverUrl || DEFAULT_URL).replace(/\/+$/, "");
  if (!cfg.apiKey) {
    await setRunState({ running: false, message: "Önce Ayarlar'dan API Anahtarını girin.", isError: true });
    return;
  }

  const chunks = [];
  for (let s = 0; s < allItems.length; s += CHUNK_SIZE) {
    chunks.push(allItems.slice(s, s + CHUNK_SIZE));
  }

  let totalAdded = 0;
  let totalUpdated = 0;
  let totalSkipped = 0;
  let totalDone = 0;

  await setRunState({
    running: true,
    total: allItems.length,
    current: 0,
    message: `Başlatılıyor (${allItems.length} ilan, ${chunks.length} paket)...`,
    isError: false,
  });

  try {
    for (let cIdx = 0; cIdx < chunks.length; cIdx++) {
      if (stopRequested) break;
      const batch = chunks[cIdx];
      let workerTabId = null;
      const enriched = [];

      const tab = await chrome.tabs.create({ url: batch[0].url, active: true });
      workerTabId = tab.id;

      for (let i = 0; i < batch.length; i++) {
        if (stopRequested) break;

        const target = batch[i];
        totalDone++;
        await setRunState({
          running: true,
          current: totalDone,
          message: `⏳ Paket ${cIdx + 1}/${chunks.length} (${totalDone}/${allItems.length}): ${target.title.slice(0, 30)}...`,
          isError: false,
        });

        if (i === 0) {
          await waitForTabComplete(workerTabId);
        } else {
          await navigateAndWait(workerTabId, target.url);
        }
        // İnsan gibi sayfayı inceleme: bekle -> kaydır -> bekle
        await sleep(randBetween(2000, 3500));

        const isBlocked = await checkAntiBotGate(workerTabId);
        if (isBlocked) {
          await setRunState({
            running: false,
            message: "⚠️ Doğrulama / CAPTCHA algılandı, tarama durduruldu. Lütfen sayfayı kendiniz kontrol edin.",
            isError: true,
          });
          return; // Leave tab open for user to inspect
        }

        // Doğal kaydırma + telefonu gizleyen buton varsa tıklama
        try {
          await chrome.scripting.executeScript({
            target: { tabId: workerTabId },
            func: () => {
              window.scrollBy({ top: 280 + Math.floor(Math.random() * 260), behavior: "smooth" });
              const btns = document.querySelectorAll(".show-phone, .showPhone, [class*='show-phone'], #phoneInfoPart button, .user-info-phones button");
              btns.forEach((b) => { try { b.click(); } catch {} });
            },
          });
          await sleep(randBetween(READ_MIN_MS, READ_MAX_MS));
        } catch {
          // ignore
        }

        const extRes = await chrome.scripting.executeScript({
          target: { tabId: workerTabId },
          files: ["content_extractor.js"],
        });
        const payload = extRes && extRes[0] ? extRes[0].result : null;
        const detail = payload && payload.items && payload.items[0] ? payload.items[0] : null;
        if (detail) {
          enriched.push({
            ...target,
            ...detail,
            url: target.url,
            listing_date: detail.listing_date || target.listing_date || "",
            location_text: detail.location_text || target.location_text || "",
          });
        } else {
          enriched.push(target);
        }

        if (i < batch.length - 1 && !stopRequested) {
          await sleep(randDelay());
        }
      }

      if (workerTabId !== null) {
        try {
          await chrome.tabs.remove(workerTabId);
        } catch {
          // ignore if user already closed it
        }
      }

      if (enriched.length) {
        const resp = await fetch(`${serverUrl}/api/review-listings`, {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-Api-Key": cfg.apiKey,
          },
          body: JSON.stringify({
            telegram_user_id: parseInt(cfg.telegramUserId || "0", 10) || 0,
            items: enriched,
          }),
        });
        const data = await resp.json();
        if (!resp.ok || !data.ok) {
          await setRunState({ running: false, message: `❌ Gönderim hatası: ${data.error || resp.status}`, isError: true });
          return;
        }
        totalAdded += data.added || 0;
        totalUpdated += data.updated || 0;
        totalSkipped += data.skipped || 0;
      }

      if (cIdx < chunks.length - 1 && !stopRequested) {
        await setRunState({
          running: true,
          current: totalDone,
          message: `✅ Paket ${cIdx + 1}/${chunks.length} bitti (${totalAdded} yeni). Rate-limit koruması için ~30 sn bekleniyor...`,
          isError: false,
        });
        await sleep(CHUNK_PAUSE_MS + Math.floor(Math.random() * 10000));
      }
    }

    if (stopRequested) {
      await setRunState({
        running: false,
        message: `⏹ Durduruldu (${totalAdded} yeni, ${totalUpdated} güncellendi).`,
        isError: false,
      });
      return;
    }

    const parts = [];
    if (totalAdded) parts.push(`${totalAdded} yeni`);
    if (totalUpdated) parts.push(`${totalUpdated} güncellendi`);
    if (totalSkipped) parts.push(`${totalSkipped} mükerrer`);
    await setRunState({
      running: false,
      message: `✅ Tümü tamamlandı (${totalDone} ilan: ${parts.join(", ")}). Telegram'a bak!`,
      isError: false,
    });
  } catch (err) {
    await setRunState({ running: false, message: `❌ Hata: ${err.message}`, isError: true });
  }
}

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (msg && msg.type === "START_BATCH_COLLECT") {
    runBatchCollect(msg.items || []);
    sendResponse({ ok: true });
  } else if (msg && msg.type === "STOP_BATCH_COLLECT") {
    stopRequested = true;
    sendResponse({ ok: true });
  }
  return true;
});
