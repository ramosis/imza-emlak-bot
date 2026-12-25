const DEFAULT_URL = "http://34.74.169.214:8787";
const PASSIVE_TTL_MS = 10 * 60 * 1000;
const recentPassiveUrls = new Map();

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function isDetailTabUrl(url) {
  const u = (url || "").toLowerCase();
  if (u.includes("sahibinden.com/ilan/")) return true;
  if (u.includes("hepsiemlak.com/") && /-\d{6,12}(?:\/|$|\?)/.test(u)) return true;
  return false;
}

async function setOpenState(patch) {
  await chrome.storage.local.set({
    openCollectState: { ...patch, updatedAt: Date.now() },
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

async function extractTabReadOnly(tabId) {
  const isBlocked = await checkAntiBotGate(tabId);
  if (isBlocked) return { blocked: true, item: null };
  const extRes = await chrome.scripting.executeScript({
    target: { tabId },
    files: ["content_extractor.js"],
  });
  const payload = extRes && extRes[0] ? extRes[0].result : null;
  const item = payload && payload.items && payload.items[0] ? payload.items[0] : null;
  return { blocked: false, item };
}

async function postReviewItems(items) {
  const cfg = await chrome.storage.local.get(["serverUrl", "apiKey", "telegramUserId"]);
  const serverUrl = (cfg.serverUrl || DEFAULT_URL).replace(/\/+$/, "");
  if (!cfg.apiKey) {
    return { ok: false, error: "Önce Ayarlar'dan API Anahtarını girin." };
  }
  const resp = await fetch(`${serverUrl}/api/review-listings`, {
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

async function collectOpenDetailTabs(closeAfter) {
  try {
    const tabs = await chrome.tabs.query({ currentWindow: true });
    const detailTabs = tabs.filter((t) => t.id && isDetailTabUrl(t.url) && t.status === "complete");
    if (!detailTabs.length) {
      await setOpenState({ message: "Açık ve yüklenmiş ilan sekmesi bulunamadı.", isError: true });
      return;
    }

    const collected = [];
    const processedTabIds = [];
    let blockedCount = 0;

    for (const tab of detailTabs) {
      try {
        const res = await extractTabReadOnly(tab.id);
        if (res.blocked) {
          blockedCount++;
          continue;
        }
        if (res.item) {
          collected.push(res.item);
          processedTabIds.push(tab.id);
        }
      } catch {
        // ignore single unreadable tab
      }
    }

    if (!collected.length) {
      const msg = blockedCount
        ? "⚠️ Açık sekmelerde doğrulama sayfası var; veri okunamadı."
        : "Açık sekmelerden ilan verisi okunamadı.";
      await setOpenState({ message: msg, isError: true });
      return;
    }

    const up = await postReviewItems(collected);
    if (!up.ok) {
      await setOpenState({ message: `❌ Gönderim hatası: ${up.error}`, isError: true });
      return;
    }

    if (closeAfter && processedTabIds.length) {
      try {
        await chrome.tabs.remove(processedTabIds);
      } catch {
        // ignore if user closed tabs
      }
    }

    const d = up.data;
    const parts = [];
    if (d.added) parts.push(`${d.added} yeni`);
    if (d.updated) parts.push(`${d.updated} güncellendi`);
    if (d.skipped) parts.push(`${d.skipped} mükerrer`);
    await setOpenState({
      message: `✅ ${collected.length} açık sekme okundu (${parts.join(", ")}). Telegram/Mini App güncellendi!`,
      isError: false,
    });
  } catch (err) {
    await setOpenState({ message: `❌ Hata: ${err.message}`, isError: true });
  }
}

chrome.tabs.onUpdated.addListener(async (tabId, changeInfo, tab) => {
  if (changeInfo.status !== "complete" || !tab || !isDetailTabUrl(tab.url)) return;
  const cfg = await chrome.storage.local.get(["passiveCapture", "apiKey"]);
  if (!cfg.passiveCapture || !cfg.apiKey) return;

  const keyUrl = tab.url.split("?")[0];
  const lastAt = recentPassiveUrls.get(keyUrl) || 0;
  if (Date.now() - lastAt < PASSIVE_TTL_MS) return;
  recentPassiveUrls.set(keyUrl, Date.now());

  await sleep(3500);
  try {
    const res = await extractTabReadOnly(tabId);
    if (res.blocked || !res.item) return;
    await postReviewItems([res.item]);
  } catch {
    // silent passive failure
  }
});

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (msg && msg.type === "COLLECT_OPEN_TABS") {
    collectOpenDetailTabs(Boolean(msg.closeAfter));
    sendResponse({ ok: true });
  }
  return true;
});
