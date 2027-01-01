(() => {
  const host = location.hostname.toLowerCase();
  const cleanText = (el) => (el ? el.textContent.replace(/\s+/g, " ").trim() : "");

  // Sahibinden isim/telefon gibi alanları CSS ::before { content: '...' } içinde saklayabiliyor
  const readStyleRuleForEl = (el, scope) => {
    if (!el || !el.classList || !el.classList.length || !scope) return "";
    const styles = scope.querySelectorAll ? scope.querySelectorAll("style") : [];
    for (const st of styles) {
      const css = st.textContent || "";
      if (!css.includes("content")) continue;
      for (const cls of el.classList) {
        if (!css.includes(cls)) continue;
        const safe = cls.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
        const m = css.match(new RegExp(`\\.${safe}(?:::?(?:before|after))?\\s*\\{[^}]*content\\s*:\\s*['"]([^'"]+)['"]`, "i"));
        if (m && m[1]) return m[1].trim();
      }
    }
    return "";
  };

  const readWithPseudo = (el, scope = document) => {
    if (!el) return "";
    const direct = cleanText(el);
    if (direct) return direct;
    try {
      const before = window.getComputedStyle(el, "::before").getPropertyValue("content");
      if (before && before !== "none" && before !== "normal") {
        const stripped = before.replace(/^["']|["']$/g, "").trim();
        if (stripped) return stripped;
      }
      const after = window.getComputedStyle(el, "::after").getPropertyValue("content");
      if (after && after !== "none" && after !== "normal") {
        const stripped = after.replace(/^["']|["']$/g, "").trim();
        if (stripped) return stripped;
      }
    } catch {
      // ignore
    }
    const styleEl = el.querySelector && el.querySelector("style");
    if (styleEl && styleEl.textContent) {
      const m = styleEl.textContent.match(/content\s*:\s*['"]([^'"]+)['"]/i);
      if (m && m[1]) return m[1].trim();
    }
    const fromScope = readStyleRuleForEl(el, scope);
    if (fromScope) return fromScope;
    if (scope !== document) {
      const fromDoc = readStyleRuleForEl(el, document);
      if (fromDoc) return fromDoc;
    }
    return "";
  };

  const firstPseudoText = (selectors, root = document) => {
    const scope = root || document;
    const isExcluded = (node) =>
      Boolean(
        node &&
          node.closest &&
          node.closest(
            "header, nav, footer, #header, .header, .header-container, .top-menu, .account-menu, .bana-ozel, .header-wrapper"
          )
      );
    for (const sel of selectors) {
      const nodes = scope.querySelectorAll(sel);
      for (const el of nodes) {
        if (isExcluded(el)) continue;
        const txt = readWithPseudo(el, scope);
        if (txt) return txt;
        const innerSpan = el.querySelector("span[class]");
        if (innerSpan && !isExcluded(innerSpan)) {
          const stxt = readWithPseudo(innerSpan, scope);
          if (stxt) return stxt;
        }
      }
    }
    return "";
  };

  const cleanMetaVal = (v, maxLen = 80) => {
    const s = String(v || "").replace(/\s+/g, " ").trim().slice(0, maxLen);
    const f = trFold(s);
    if (!s || f === "-" || f === "yok" || f === "bilinmiyor" || f === "seciniz" || f.includes("belirtilmemis")) {
      return "";
    }
    return s;
  };
  const parseDigits = (txt) => {
    const d = (txt || "").replace(/[^\d]/g, "");
    return d ? parseInt(d, 10) : 0;
  };
  const cleanPhone = (txt) => {
    const m = (txt || "").match(/(?:\+?90|0)?\s*\(?\s*[2-5]\d{2}\s*\)?[\s.\-]?\d{3}[\s.\-]?\d{2}[\s.\-]?\d{2}/);
    return m ? m[0].replace(/\s+/g, " ").trim() : "";
  };
  const absUrl = (href) => {
    try {
      return new URL(href, location.origin).href.split("?")[0];
    } catch {
      return "";
    }
  };
  const trFold = (txt) =>
    String(txt || "")
      .replace(/İ/g, "I")
      .replace(/ı/g, "i")
      .replace(/[Ğğ]/g, "g")
      .replace(/[Üü]/g, "u")
      .replace(/[Şş]/g, "s")
      .replace(/[Öö]/g, "o")
      .replace(/[Çç]/g, "c")
      .toLowerCase();
  const isPageUnavailable = () => {
    const bodyLow = trFold((document.body ? document.body.innerText : "").slice(0, 4500));
    const phrases = [
      "goruntulemek istediginiz ilan yayinda degildir",
      "ilan yayinda degildir",
      "ilan yayinda degil",
      "yayindan kaldirilmistir",
      "yayindan kaldirildi",
      "aradiginiz ilan bulunamadi",
      "aradiginiz sayfa artik bulunamiyor",
      "aradiginiz sayfa bulunamadi",
      "sayfa artik bulunamiyor",
      "ilan aktif degildir",
      "benzer ilanlara asagidan ulasabilirsiniz",
    ];
    return phrases.some((p) => bodyLow.includes(p)) || Boolean(document.querySelector(".classified-unavailable, .passive-classified"));
  };
  const isValidListingPhoto = (src) => {
    if (!src || !src.startsWith("http")) return false;
    const low = src.toLowerCase();
    return !(
      low.includes("assets/images/") ||
      low.includes("iconhas") ||
      low.includes("no-image") ||
      low.includes("blank:") ||
      low.includes("spacer") ||
      low.includes("logo") ||
      low.includes("favicon") ||
      low.endsWith(".svg")
    );
  };
  const upgradeSahibindenImg = (src) => {
    if (!isValidListingPhoto(src)) return "";
    let out = src.replace(/\/(?:s_thmb_|lthmb_|m_thmb_|thmb_)/g, "/x5_").replace(/_thmb\./g, ".");
    if (out.toLowerCase().endsWith(".avif")) {
      out = out.slice(0, -5) + ".jpg";
    }
    return out;
  };

  const items = [];
  const seen = new Set();

  const extractCoordsFromPage = () => {
    const validTR = (lat, lng) =>
      Number.isFinite(lat) && Number.isFinite(lng) && lat >= 35 && lat <= 43 && lng >= 25 && lng <= 46;
    const parseF = (v) => {
      const n = parseFloat(String(v || "").replace(",", "."));
      return Number.isFinite(n) ? n : 0;
    };
    // 1. Sahibinden #gmap ve genel data-lat / data-lon / data-latitude / data-longitude öznitelikleri
    const mapEls = document.querySelectorAll(
      "#gmap[data-lat], [data-lat][data-lon], [data-lat][data-lng], [data-latitude][data-longitude]"
    );
    for (const el of mapEls) {
      const lat = parseF(el.getAttribute("data-lat") || el.getAttribute("data-latitude"));
      const lng = parseF(el.getAttribute("data-lon") || el.getAttribute("data-lng") || el.getAttribute("data-longitude"));
      if (validTR(lat, lng)) return { lat: Number(lat.toFixed(6)), lng: Number(lng.toFixed(6)) };
    }
    // 2. JSON-LD geo.latitude / geo.longitude
    for (const sc of document.querySelectorAll('script[type="application/ld+json"]')) {
      try {
        const obj = JSON.parse(sc.textContent || "");
        const arr = Array.isArray(obj) ? obj : [obj];
        for (const item of arr) {
          const geo = item && item.geo;
          if (geo) {
            const lat = parseF(geo.latitude);
            const lng = parseF(geo.longitude);
            if (validTR(lat, lng)) return { lat: Number(lat.toFixed(6)), lng: Number(lng.toFixed(6)) };
          }
        }
      } catch {}
    }
    // 3. Inline script içindeki lat/lon koordinatları (pasif DOM okuma)
    for (const sc of document.querySelectorAll("script:not([src])")) {
      const txt = sc.textContent || "";
      if (!txt || txt.length > 120000) continue;
      const m =
        txt.match(/["']?(?:lat|latitude)["']?\s*[:=]\s*["']?(3[5-9]\.\d{3,8}|4[0-2]\.\d{3,8})["']?[^}]{0,120}?["']?(?:lon|lng|longitude)["']?\s*[:=]\s*["']?(2[5-9]\.\d{3,8}|3[0-9]\.\d{3,8}|4[0-5]\.\d{3,8})["']?/i);
      if (m) {
        const lat = parseF(m[1]);
        const lng = parseF(m[2]);
        if (validTR(lat, lng)) return { lat: Number(lat.toFixed(6)), lng: Number(lng.toFixed(6)) };
      }
    }
    return { lat: 0, lng: 0 };
  };

  // Sadece herkese açık coğrafi konum ID'lerini okur; cookie / oturum bilgilerine kesinlikle dokunmaz.
  const extractLocationFromPage = () => {
    const out = { city_id: 0, town_id: 0, neighborhood_id: 0, geo_region_id: 0, town_name: "" };
    const parseIntSafe = (v) => {
      const m = String(v || "").match(/\d+/);
      return m ? parseInt(m[0], 10) : 0;
    };
    document.querySelectorAll("[data-name][data-value], .facetedSearch [data-id], .search-result-bc a").forEach((el) => {
      const dn = (el.getAttribute("data-name") || "").toLowerCase();
      const dv = el.getAttribute("data-value") || el.getAttribute("data-id") || "";
      if (dn === "city" && dv) out.city_id = parseIntSafe(dv);
      if (dn === "town" && dv) out.town_id = parseIntSafe(dv);
      if ((dn === "quarter" || dn === "neighborhood") && dv) out.neighborhood_id = parseIntSafe(dv);
      if (dn === "geo_region" && dv) out.geo_region_id = parseIntSafe(dv);
    });
    const bcLinks = Array.from(document.querySelectorAll(".search-result-bc li.bc-item > a span"));
    if (bcLinks.length >= 6) out.town_name = cleanText(bcLinks[5]);
    if (!out.city_id) {
      const mCity = (document.body ? document.body.innerHTML.slice(0, 40000) : "").match(/data-name=["']city["'][^>]*data-value=["'](\d+)["']/i);
      if (mCity) out.city_id = parseInt(mCity[1], 10);
    }
    return out;
  };

  const extractSearchConfig = () => {
    const cfg = { searchBaseUrl: "", cityListUrl: "", citySearchUrl: "" };
    for (const sc of document.querySelectorAll("script:not([src])")) {
      const txt = sc.textContent || "";
      if (!txt.includes("SahibindenCfg")) continue;
      const b = txt.match(/searchBaseUrl\s*=\s*['"]([^'"]+)['"]/);
      const cl = txt.match(/cityListUrl\s*=\s*['"]([^'"]+)['"]/);
      const cs = txt.match(/citySearchUrl\s*=\s*['"]([^'"]+)['"]/);
      if (b) cfg.searchBaseUrl = b[1];
      if (cl) cfg.cityListUrl = cl[1];
      if (cs) cfg.citySearchUrl = cs[1];
      break;
    }
    return cfg;
  };

  const detectPageSellerFilter = () => {
    const p = (location.pathname || "").toLowerCase();
    if (/\/sahibinden(?:\/|$)/.test(p)) return "Sahibinden";
    if (/\/emlak-ofisinden(?:\/|$)/.test(p)) return "Emlak Ofisinden";
    if (/\/insaat-firmasindan(?:\/|$)/.test(p)) return "İnşaat Firmasından";
    if (/\/bankadan(?:\/|$)/.test(p)) return "Bankadan";
    if (/\/turizm-isletmesinden(?:\/|$)/.test(p)) return "Turizm İşletmesinden";
    const bcText = Array.from(document.querySelectorAll(".search-result-bc, .breadcrumb, .activeFilter, .facetSelected"))
      .map((el) => cleanText(el).toLowerCase())
      .join(" ");
    if (bcText.includes("emlak ofisinden")) return "Emlak Ofisinden";
    if (bcText.includes("inşaat firmasından") || bcText.includes("insaat firmasindan")) return "İnşaat Firmasından";
    if (bcText.includes("bankadan")) return "Bankadan";
    if (bcText.includes("turizm işletmesinden") || bcText.includes("turizm isletmesinden")) return "Turizm İşletmesinden";
    if (bcText.includes("kimden: sahibinden") || bcText.includes("kimden sahibinden")) return "Sahibinden";
    return "";
  };

  if (host.includes("sahibinden.com")) {
    const pageUnavailable = isPageUnavailable();
    if (pageUnavailable) {
      const mIdPath = location.pathname.match(/-(\d{7,12})(?:\/|$)/);
      const pathExtId = mIdPath ? mIdPath[1] : "";
      if (pathExtId) {
        items.push({
          is_detail: true,
          is_inactive: true,
          url: absUrl(location.href),
          portal: "sahibinden",
          external_id: pathExtId,
          seller_type: "Yayında Değil",
        });
      }
      return { host, pageUrl: location.href, isPageUnavailable: true, items };
    }
    const pageLocMeta = extractLocationFromPage();
    const pageSellerFilter = detectPageSellerFilter();
    extractSearchConfig();
    const rows = document.querySelectorAll("table#searchResultsTable tr.searchResultsItem[data-id]");
    if (rows.length > 0) {
      rows.forEach((tr) => {
        // Gizli anti-bot / honeypot satırlarını kesinlikle atla
        try {
          const stTr = window.getComputedStyle(tr);
          const rectTr = tr.getBoundingClientRect();
          if (
            stTr.display === "none" ||
            stTr.visibility === "hidden" ||
            parseFloat(stTr.opacity || "1") === 0 ||
            rectTr.height < 12 ||
            rectTr.width < 80
          ) {
            return;
          }
        } catch {}
        const a = tr.querySelector("a.classifiedTitle") || tr.querySelector("td.searchResultsTitleValue a");
        if (!a) return;
        const url = absUrl(a.getAttribute("href"));
        if (!url || seen.has(url)) return;
        const lowUrl = url.toLowerCase();
        if (
          (lowUrl.includes("/ilan/") || lowUrl.includes("/listing/")) &&
          !lowUrl.includes("/ilan/emlak-") &&
          !lowUrl.includes("/listing/real-estate-") &&
          !lowUrl.includes("/listing/emlak-")
        ) {
          return;
        }
        seen.add(url);
        const title = cleanText(a);
        const price = parseDigits(cleanText(tr.querySelector("td.searchResultsPriceValue")));
        const dateTxt = cleanText(tr.querySelector("td.searchResultsDateValue"));
        const locEl = tr.querySelector("td.searchResultsLocationValue");
        const locTxt = locEl
          ? locEl.innerHTML
              .split(/<br\s*\/?>/i)
              .map((s) => s.replace(/<[^>]+>/g, " ").replace(/\s+/g, " ").trim())
              .filter(Boolean)
              .join(" / ")
          : "";
        const attrsList = Array.from(tr.querySelectorAll("td.searchResultsAttributeValue"))
          .map((td) => cleanText(td))
          .filter(Boolean);
        const attrs = attrsList.join(" | ");
        const firstM2 = attrsList.find((x) => /^\d{2,5}$/.test(x.replace(/[^\d]/g, "")));
        const listGross = firstM2 ? parseDigits(firstM2) : 0;
        const hasStore = Boolean(
          tr.querySelector(
            ".store-icon, .classifiedStoreIcon, [title*='Mağaza'], [title*='Emlak Ofis'], [alt*='Mağaza'], [alt*='Emlak Ofis'], [data-is-store='true']"
          )
        );
        const rowSellerType = pageSellerFilter || (hasStore ? "Emlak Ofisi / Firma" : "");
        let photoUrl = "";
        for (const im of tr.querySelectorAll("td.searchResultsLargeThumbnail img, td.searchResultsSmallThumbnail img")) {
          const raw = im.getAttribute("data-src") || im.getAttribute("data-original") || im.getAttribute("src") || "";
          const up = upgradeSahibindenImg(raw);
          if (up) {
            photoUrl = up;
            break;
          }
        }
        items.push({
          is_detail: false,
          url,
          portal: "sahibinden",
          external_id: tr.getAttribute("data-id") || "",
          title,
          price,
          location_text: locTxt,
          sahibinden_city_id: pageLocMeta.city_id || 0,
          sahibinden_town_id: pageLocMeta.town_id || 0,
          sahibinden_neighborhood_id: pageLocMeta.neighborhood_id || 0,
          listing_date: dateTxt,
          specs_text: attrs,
          gross_sqm: listGross,
          net_sqm: 0,
          photo_url: photoUrl,
          photo_urls: photoUrl ? [photoUrl] : [],
          advertiser_name: "",
          advertiser_phone: "",
          seller_type: rowSellerType,
        });
      });
    } else if (
      /^\/(?:ilan\/emlak-|listing\/(?:real-estate|emlak)-)/i.test(location.pathname)
    ) {
      const mIdPath = location.pathname.match(/-(\d{7,12})(?:\/|$)/);
      const pathExtId = mIdPath ? mIdPath[1] : "";
      if (isPageUnavailable()) {
        items.push({
          is_detail: true,
          is_inactive: true,
          url: absUrl(location.href),
          portal: "sahibinden",
          external_id: pathExtId,
          seller_type: "Yayında Değil",
        });
        return { host, pageUrl: location.href, items };
      }
      const title = cleanText(document.querySelector(".classifiedDetailTitle h1, h1")) || document.title;
      const price = parseDigits(cleanText(document.querySelector(".classifiedPriceValue, .classifiedInfo h3")));
      const loc = Array.from(document.querySelectorAll(".classifiedLocation a, .classifiedInfo h2 a"))
        .map((a) => cleanText(a))
        .filter(Boolean)
        .join(" / ");

      let listingDate = "";
      let kimden = "";
      let externalId = cleanText(document.querySelector("#classifiedId, .classifiedId")).replace(/[^\d]/g, "");
      if (!externalId) {
        const hid = document.querySelector("#classifiedIdValue, #attrClassifiedId");
        if (hid) externalId = (hid.value || "").trim();
      }
      const specs = [];
      let grossSqm = 0;
      let netSqm = 0;
      let buildingAge = "";
      let inSite = 0;
      let builderName = "";
      let zoningStatus = "";
      let kaksEmsal = "";
      let gabari = "";
      let deedStatus = "";
      let adaNo = "";
      let parselNo = "";
      document.querySelectorAll(".classifiedInfoList .classifiedInfoItem, .classifiedInfoList li").forEach((row) => {
        const k = cleanText(row.querySelector("dt, strong")).toLowerCase();
        const kFold = trFold(k);
        const v = cleanText(row.querySelector("dd, span"));
        if (!k || !v) return;
        if (kFold.includes("ilan no") && !externalId) externalId = v.replace(/[^\d]/g, "");
        if (kFold.includes("ilan tarihi")) listingDate = v;
        if (kFold.includes("kimden")) kimden = v;
        if (kFold.includes("oda")) specs.push(v);
        if (kFold.includes("bina yasi")) {
          buildingAge = v;
          specs.push(`Yaş: ${v}`);
        }
        if (kFold.includes("site icerisinde")) {
          if (trFold(v).includes("evet")) {
            inSite = 1;
            specs.push("Site İçi");
          }
        }
        if (kFold.includes("site adi")) {
          const vn = cleanMetaVal(v, 60);
          if (vn) builderName = vn;
        }
        if (kFold.includes("imar durumu") || kFold === "imar") {
          const zv = cleanMetaVal(v, 80);
          if (zv) {
            zoningStatus = zv;
            specs.push(`İmar: ${zv}`);
          }
        }
        if (kFold.includes("kaks") || kFold.includes("emsal")) {
          const kv = cleanMetaVal(v, 40);
          if (kv) {
            kaksEmsal = kv;
            specs.push(`Emsal: ${kv}`);
          }
        }
        if (kFold.includes("gabari")) {
          const gv = cleanMetaVal(v, 40);
          if (gv) {
            gabari = gv;
            specs.push(`Gabari: ${gv}`);
          }
        }
        if (kFold.includes("tapu durumu") || kFold === "tapu") {
          const dv = cleanMetaVal(v, 60);
          if (dv) {
            deedStatus = dv;
            specs.push(`Tapu: ${dv}`);
          }
        }
        if (kFold === "ada" || kFold.includes("ada no")) {
          const av = cleanMetaVal(v, 30);
          if (av) adaNo = av;
        }
        if (kFold === "parsel" || kFold.includes("parsel no")) {
          const pv = cleanMetaVal(v, 30);
          if (pv) parselNo = pv;
        }
        if (k.includes("brüt")) {
          const g = parseDigits(v);
          if (g) {
            grossSqm = g;
            specs.push(`Brüt: ${g} m²`);
          }
        } else if (k.includes("net")) {
          const n = parseDigits(v);
          if (n) {
            netSqm = n;
            specs.push(`Net: ${n} m²`);
          }
        } else if (k === "m²" || k.includes("m²")) {
          const a = parseDigits(v);
          if (a && !grossSqm) {
            grossSqm = a;
            specs.push(`${a} m²`);
          }
        }
      });
      if (adaNo || parselNo) {
        specs.push(`Ada/Parsel: ${adaNo || "-"}/${parselNo || "-"}`);
      }
      if (!externalId) {
        const mId = location.pathname.match(/-(\d{7,12})(?:\/|$)/);
        if (mId) externalId = mId[1];
      }

      // Yayınlayan kişi / mağaza adı — yalnızca ilanın satıcı kutusundan okunur; giriş yapılmış üst menüdeki kendi ofis adı hariç tutulur
      const sellerBox =
        document.querySelector(
          ".classifiedUserBox, .classifiedUserContent, #classifiedUserBox, .user-info-module, .classified-user-info"
        ) || document;
      const kimdenNorm = (kimden || "").replace(/İ/g, "I").replace(/ı/g, "i").toLowerCase();
      const isSahibindenKimden = kimdenNorm.includes("sahibinden");
      const loggedAccountNames = new Set(
        Array.from(
          document.querySelectorAll(
            "header .user-info-store-name, header .store-name, header .username, #header .store-name, .header-container .store-name, .account-menu .store-name, .bana-ozel .store-name"
          )
        )
          .map((n) => cleanText(n).replace(/İ/g, "I").replace(/ı/g, "i").toLowerCase())
          .filter(Boolean)
      );
      let storeName = isSahibindenKimden
        ? ""
        : firstPseudoText(
            [
              ".user-info-store-name",
              ".storeInfo h3",
              ".store-name",
              ".classifiedUserContent .storeName",
              ".classifiedUserBox .storeName",
              ".storeName",
            ],
            sellerBox
          );
      if (storeName) {
        const snNorm = storeName.replace(/İ/g, "I").replace(/ı/g, "i").toLowerCase();
        if (loggedAccountNames.has(snNorm) && !kimdenNorm.includes("emlak") && !kimdenNorm.includes("magaza") && !kimdenNorm.includes("mağaza")) {
          storeName = "";
        }
      }
      const personSelectors = [
        ".username-info-area h5 span",
        ".username-info-area h5",
        ".username-info-area",
        ".sticky-header-indivudial-name span",
        ".sticky-header-indivudial-name",
        ".user-info-agent h3",
        ".classifiedUserBox h5 span",
        ".classifiedUserBox h5",
      ];
      const personName =
        firstPseudoText(personSelectors, sellerBox) ||
        (sellerBox !== document ? firstPseudoText(personSelectors, document) : "");
      const advertiserName = [storeName, personName]
        .filter((v, idx, arr) => v && arr.indexOf(v) === idx)
        .join(" — ");

      // Telefon numarası — sellerBox öncelikli (header hariç), CSS pseudo/style + data-* + tel: desteği
      let advertiserPhone = "";
      const phoneSelectors =
        ".user-info-phones dd, .user-info-phones span, .user-info-phones a, dl.user-info-phones dd, #phoneInfoPart dd, #phoneInfoPart span, .pretty-phone-part, .classifiedUserBox dd, .classifiedUserBox span, .classifiedUserBox a, .classifiedUserContent a[href^='tel:'], .classifiedUserContent span, [data-phone], [data-tel], [data-content]";
      const phoneRoots = sellerBox !== document ? [sellerBox, document] : [document];
      for (const rootScope of phoneRoots) {
        for (const node of rootScope.querySelectorAll(phoneSelectors)) {
          if (node.closest && node.closest("header, nav, footer, #header, .header-container, .account-menu")) continue;
          const candidates = [
            node.getAttribute && node.getAttribute("href"),
            node.getAttribute && node.getAttribute("data-phone"),
            node.getAttribute && node.getAttribute("data-tel"),
            node.getAttribute && node.getAttribute("data-content"),
            readWithPseudo(node, rootScope),
            cleanText(node),
          ];
          try {
            const b = window.getComputedStyle(node, "::before").getPropertyValue("content");
            if (b && b !== "none" && b !== "normal") candidates.push(b.replace(/^["']|["']$/g, ""));
            const a = window.getComputedStyle(node, "::after").getPropertyValue("content");
            if (a && a !== "none" && a !== "normal") candidates.push(a.replace(/^["']|["']$/g, ""));
          } catch {}
          for (const raw of candidates) {
            const candidate = cleanPhone(raw);
            if (candidate) {
              advertiserPhone = candidate;
              break;
            }
          }
          if (advertiserPhone) break;
        }
        if (advertiserPhone) break;
      }
      if (!advertiserPhone && sellerBox !== document) {
        const candidate = cleanPhone(sellerBox.innerText || "");
        if (candidate) advertiserPhone = candidate;
      }
      if (!advertiserPhone && document.querySelector(".classifiedNoPhone")) {
        advertiserPhone = "Gizli (Sadece Mesaj)";
      }

      const sellerType = isSahibindenKimden
        ? (kimden || "Sahibinden")
        : (storeName || (kimden && !kimdenNorm.includes("sahibinden"))
            ? (kimden || "Emlak Ofisi / Firma")
            : (kimden || "Sahibinden"));

      // Tüm galeri fotoğrafları (en fazla 10; data-src/data-lazy/srcset destekli, ikon hariç)
      const gallerySet = new Set();
      document
        .querySelectorAll(
          ".classifiedDetailMainPhoto img, .classifiedDetailThumbList img, .classifiedDetailThumbListContainer img, .classifiedDetailPhotos img, #classifiedDetailPhoto img, .mega-photo img"
        )
        .forEach((im) => {
          const raw =
            im.getAttribute("data-src") ||
            im.getAttribute("data-lazy") ||
            im.getAttribute("data-original") ||
            im.getAttribute("src") ||
            "";
          const up = upgradeSahibindenImg(raw);
          if (up) gallerySet.add(up);
        });
      if (gallerySet.size === 0) {
        document.querySelectorAll(".classifiedDetailMainPhoto source[srcset], .classifiedDetailThumbList source[srcset]").forEach((srcEl) => {
          const ss = (srcEl.getAttribute("srcset") || "").split(",")[0].trim().split(" ")[0];
          const up = upgradeSahibindenImg(ss);
          if (up) gallerySet.add(up);
        });
      }
      const ogImg = document.querySelector("meta[property='og:image']");
      if (gallerySet.size === 0 && ogImg && ogImg.getAttribute("content")) {
        const ogUp = upgradeSahibindenImg(ogImg.getAttribute("content"));
        if (ogUp) gallerySet.add(ogUp);
      }
      const photoUrls = Array.from(gallerySet).slice(0, 10);
      const coords = extractCoordsFromPage();
      const descText = cleanText(
        document.querySelector("#classifiedDescription, .classifiedDescription")
      ).slice(0, 1600);
      const selectedFeats = Array.from(
        document.querySelectorAll("#classifiedProperties li.selected, .classifiedProperties li.selected, ul.properties li.selected")
      )
        .map((li) => cleanText(li))
        .filter((t) => t && t.length < 40)
        .slice(0, 14);
      const fullSpecs = [...specs, ...selectedFeats].filter(Boolean).join(" | ").slice(0, 260);

      items.push({
        is_detail: true,
        url: absUrl(location.href),
        portal: "sahibinden",
        external_id: externalId,
        title,
        price,
        location_text: loc,
        sahibinden_city_id: pageLocMeta.city_id || 0,
        sahibinden_town_id: pageLocMeta.town_id || 0,
        sahibinden_neighborhood_id: pageLocMeta.neighborhood_id || 0,
        lat: coords.lat || 0,
        lng: coords.lng || 0,
        building_age: buildingAge,
        in_site: inSite,
        builder_name: builderName,
        zoning_status: zoningStatus,
        kaks_emsal: kaksEmsal,
        gabari: gabari,
        deed_status: deedStatus,
        ada_no: adaNo,
        parsel_no: parselNo,
        description: descText,
        listing_date: listingDate,
        specs_text: fullSpecs,
        gross_sqm: grossSqm,
        net_sqm: netSqm,
        photo_url: photoUrls[0] || "",
        photo_urls: photoUrls,
        advertiser_name: advertiserName,
        advertiser_phone: advertiserPhone,
        seller_type: sellerType,
      });
    }
  } else if (host.includes("hepsiemlak.com")) {
    const cards = document.querySelectorAll("li.listing-item, .listing-item");
    if (cards.length > 0) {
      cards.forEach((card) => {
        const a = card.querySelector("a.card-link") || card.querySelector("a[href*='-']");
        if (!a) return;
        const url = absUrl(a.getAttribute("href"));
        if (!url || seen.has(url)) return;
        const lowUrl = url.toLowerCase();
        if (
          (lowUrl.includes("/ilan/") || lowUrl.includes("/listing/")) &&
          !lowUrl.includes("/ilan/emlak-") &&
          !lowUrl.includes("/listing/real-estate-") &&
          !lowUrl.includes("/listing/emlak-")
        ) {
          return;
        }
        seen.add(url);
        const mId = url.match(/-(\d{6,12})(?:\/|$)/);
        const title = cleanText(card.querySelector(".list-view-title, h3")) || cleanText(a);
        const price = parseDigits(cleanText(card.querySelector(".list-view-price")));
        const locTxt = cleanText(card.querySelector(".list-view-location"));
        const dateTxt = cleanText(card.querySelector(".list-view-date"));
        const firmTxt = cleanText(card.querySelector(".firm-link, .company-name"));
        const specs = Array.from(card.querySelectorAll(".celly"))
          .map((s) => cleanText(s))
          .filter(Boolean)
          .slice(0, 3)
          .join(" | ");
        const photoUrls = [];
        for (const im of card.querySelectorAll("img.list-view-image, .img-wrap img, img")) {
          const u = im.getAttribute("data-src") || im.getAttribute("src") || "";
          if (isValidListingPhoto(u)) {
            photoUrls.push(u);
            break;
          }
        }
        items.push({
          is_detail: false,
          url,
          portal: "hepsiemlak",
          external_id: mId ? mId[1] : "",
          title,
          price,
          location_text: locTxt,
          listing_date: dateTxt,
          specs_text: specs,
          photo_url: photoUrls[0] || "",
          photo_urls: photoUrls,
          advertiser_name: firmTxt,
          advertiser_phone: "",
          seller_type: firmTxt ? "Emlak Ofisi / Firma" : "",
        });
      });
    } else {
      const h1 = document.querySelector("h1");
      if (isPageUnavailable()) {
        const mIdDead = location.pathname.match(/-(\d{6,12})(?:\/|$)/);
        items.push({
          is_detail: true,
          is_inactive: true,
          url: absUrl(location.href),
          portal: "hepsiemlak",
          external_id: mIdDead ? mIdDead[1] : "",
          seller_type: "Yayında Değil",
        });
        return { host, pageUrl: location.href, items };
      }
      if (h1) {
        const mId = location.pathname.match(/-(\d{6,12})(?:\/|$)/);
        const firmName = firstPseudoText([".firm-name", ".detail-company-name", ".owner-firm"]);
        const ownerName = firstPseudoText([".consultant-name", ".owner-name", ".detail-info-user-name", ".user-name"]);
        const advertiserName = [firmName, ownerName].filter(Boolean).join(" — ");
        let advertiserPhone = "";
        for (const pn of document.querySelectorAll(".phone-number, .detail-phone-number, a[href^='tel:']")) {
          const candidate = cleanPhone(readWithPseudo(pn) || pn.getAttribute("href") || "");
          if (candidate) {
            advertiserPhone = candidate;
            break;
          }
        }
        const gSet = new Set();
        document.querySelectorAll(".detail-slider img, .swiper-slide img").forEach((im) => {
          const u = im.getAttribute("data-src") || im.getAttribute("data-original") || im.getAttribute("src") || "";
          if (isValidListingPhoto(u)) gSet.add(u);
        });
        const ogImg = document.querySelector("meta[property='og:image']");
        if (gSet.size === 0 && ogImg && isValidListingPhoto(ogImg.getAttribute("content"))) {
          gSet.add(ogImg.getAttribute("content"));
        }
        const photoUrls = Array.from(gSet).slice(0, 10);
        let heGross = 0;
        let heNet = 0;
        let heZoning = "";
        let heKaks = "";
        let heGabari = "";
        let heDeed = "";
        let heAda = "";
        let heParsel = "";
        const heSpecs = [];
        document.querySelectorAll(".spec-item, .adv-info-list li, .detail-info-list li").forEach((li) => {
          const txt = cleanText(li);
          const low = txt.toLowerCase();
          const lowFold = trFold(txt);
          const spParts = txt.split(":");
          const labelPart = spParts.length >= 2 ? trFold(spParts[0]) : lowFold;
          const valPart = spParts.length >= 2 ? spParts.slice(1).join(":").trim() : "";
          if (low.includes("brüt") && low.includes("net")) {
            const nums = txt.match(/\d+/g) || [];
            if (nums[0]) heGross = parseInt(nums[0], 10);
            if (nums[1]) heNet = parseInt(nums[1], 10);
          } else if (low.includes("brüt")) {
            const g = parseDigits(txt);
            if (g) heGross = g;
          } else if (low.includes("net")) {
            const n = parseDigits(txt);
            if (n) heNet = n;
          } else if (low.includes("oda") && txt.length < 30) {
            heSpecs.push(txt);
          } else if (labelPart.includes("imar durumu") && valPart) {
            heZoning = cleanMetaVal(valPart, 80);
            if (heZoning) heSpecs.push(`İmar: ${heZoning}`);
          } else if ((labelPart.includes("kaks") || labelPart.includes("emsal")) && valPart) {
            heKaks = cleanMetaVal(valPart, 40);
            if (heKaks) heSpecs.push(`Emsal: ${heKaks}`);
          } else if (labelPart.includes("gabari") && valPart) {
            heGabari = cleanMetaVal(valPart, 40);
            if (heGabari) heSpecs.push(`Gabari: ${heGabari}`);
          } else if (labelPart.includes("tapu durumu") && valPart) {
            heDeed = cleanMetaVal(valPart, 60);
            if (heDeed) heSpecs.push(`Tapu: ${heDeed}`);
          } else if ((labelPart === "ada" || labelPart.includes("ada no")) && valPart) {
            heAda = cleanMetaVal(valPart, 30);
          } else if ((labelPart === "parsel" || labelPart.includes("parsel no")) && valPart) {
            heParsel = cleanMetaVal(valPart, 30);
          }
        });
        if (heAda || heParsel) heSpecs.push(`Ada/Parsel: ${heAda || "-"}/${heParsel || "-"}`);
        if (heGross) heSpecs.push(`Brüt: ${heGross} m²`);
        if (heNet) heSpecs.push(`Net: ${heNet} m²`);
        const heCoords = extractCoordsFromPage();
        const heDesc = cleanText(document.querySelector(".description-content, #description, .detail-description")).slice(0, 1600);
        items.push({
          is_detail: true,
          url: absUrl(location.href),
          portal: "hepsiemlak",
          external_id: mId ? mId[1] : "",
          title: cleanText(h1),
          price: parseDigits(cleanText(document.querySelector(".fz24-text, .price"))),
          location_text: cleanText(document.querySelector(".detail-info-location")),
          lat: heCoords.lat || 0,
          lng: heCoords.lng || 0,
          zoning_status: heZoning,
          kaks_emsal: heKaks,
          gabari: heGabari,
          deed_status: heDeed,
          ada_no: heAda,
          parsel_no: heParsel,
          description: heDesc,
          listing_date: "",
          specs_text: heSpecs.join(" | "),
          gross_sqm: heGross,
          net_sqm: heNet,
          photo_url: photoUrls[0] || "",
          photo_urls: photoUrls,
          advertiser_name: advertiserName,
          advertiser_phone: advertiserPhone,
          seller_type: firmName ? "Emlak Ofisi / Firma" : "Sahibinden",
        });
      }
    }
  }

  return { host, pageUrl: location.href, items };
})();
