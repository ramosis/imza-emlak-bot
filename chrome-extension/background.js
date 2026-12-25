const DEFAULT_URL = "http://34.74.169.214:8787";
const PASSIVE_TTL_MS = 2 * 60 * 1000;
const recentPassiveUrls = new Map();

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function isDetailTabUrl(url) {
  const u = (url || "").toLowerCase();
  if (u.includes("sahibinden.com/ilan/") || u.includes("sahibinden.com/listing/")) return true;
  if (u.includes("hepsiemlak.com/") && /-\d{6,12}(?:\/|$|\?)/.test(u)) return true;
  return false;
}

async function setOpenState(patch) {
  await chrome.storage.local.set({
    openCollectState: { ...patch, updatedAt: Date.now() },
  });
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
  await waitForTabReady(tabId, 7000);
  const runExtract = async () => {
    const isBlocked = await checkAntiBotGate(tabId);
    if (isBlocked) return { blocked: true, item: null };
    const extRes = await chrome.scripting.executeScript({
      target: { tabId },
      files: ["content_extractor.js"],
    });
    const payload = extRes && extRes[0] ? extRes[0].result : null;
    const item = payload && payload.items && payload.items[0] ? payload.items[0] : null;
    return { blocked: false, item };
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

chrome.tabs.onUpdated.addListener(async (tabId, changeInfo, tab) => {
  if (changeInfo.status !== "complete" || !tab || !isDetailTabUrl(tab.url)) return;
  const cfg = await chrome.storage.local.get(["passiveCapture", "apiKey"]);
  if (cfg.passiveCapture === false || !cfg.apiKey) return;

  const keyUrl = tab.url.split("?")[0].replace(/\/+$/, "");
  const lastAt = recentPassiveUrls.get(keyUrl) || 0;
  if (Date.now() - lastAt < PASSIVE_TTL_MS) return;

  await sleep(2200);
  try {
    const res = await extractTabReadOnly(tabId, true);
    if (res.blocked || !res.item) return;
    const up = await postFsboItems([res.item]);
    if (up.ok) {
      recentPassiveUrls.set(keyUrl, Date.now());
      const d = up.data;
      if (d.added || d.updated) {
        await setOpenState({
          message: `🟢 FSBO otomatik güncellendi (${d.added ? "yeni kayıt" : "detay & foto eklendi"}).`,
          isError: false,
        });
      }
    }
  } catch {
    // pasif arka plan hatasını yut
  }
});

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (msg && msg.type === "COLLECT_OPEN_TABS") {
    collectOpenDetailTabs(Boolean(msg.closeAfter)).then((r) => sendResponse(r));
    return true;
  }
  return false;
});
