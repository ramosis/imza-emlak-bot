(() => {
  const host = location.hostname.toLowerCase();
  const cleanText = (el) => (el ? el.textContent.replace(/\s+/g, " ").trim() : "");
  const firstText = (selectors) => {
    for (const sel of selectors) {
      const txt = cleanText(document.querySelector(sel));
      if (txt) return txt;
    }
    return "";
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
  const upgradeSahibindenImg = (src) => {
    if (!src || !src.startsWith("http") || src.includes("spacer") || src.includes("logo")) return "";
    return src.replace(/\/s_thmb_|\/thmb_/g, "/x5_").replace(/_thmb\./g, ".");
  };

  const items = [];
  const seen = new Set();

  if (host.includes("sahibinden.com")) {
    const rows = document.querySelectorAll("table#searchResultsTable tr.searchResultsItem[data-id]");
    if (rows.length > 0) {
      rows.forEach((tr) => {
        const a = tr.querySelector("a.classifiedTitle") || tr.querySelector("td.searchResultsTitleValue a");
        if (!a) return;
        const url = absUrl(a.getAttribute("href"));
        if (!url || seen.has(url)) return;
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
        const attrs = Array.from(tr.querySelectorAll("td.searchResultsAttributeValue"))
          .map((td) => cleanText(td))
          .filter(Boolean)
          .join(" | ");
        const hasStore = Boolean(
          tr.querySelector(".store-icon, [title*='Mağaza'], [title*='Emlak'], td.searchResultsTitleValue img")
        );
        const thumbImg = tr.querySelector("td.searchResultsLargeThumbnail img, td.searchResultsSmallThumbnail img");
        const photoUrl = thumbImg ? (thumbImg.getAttribute("data-src") || thumbImg.getAttribute("src") || "") : "";
        items.push({
          url,
          portal: "sahibinden",
          external_id: tr.getAttribute("data-id") || "",
          title,
          price,
          location_text: locTxt,
          listing_date: dateTxt,
          specs_text: attrs,
          photo_url: photoUrl.startsWith("http") ? photoUrl : "",
          photo_urls: photoUrl.startsWith("http") ? [photoUrl] : [],
          advertiser_name: "",
          advertiser_phone: "",
          seller_type: hasStore ? "Emlak Ofisi / Firma" : "",
        });
      });
    } else if (location.pathname.includes("/ilan/")) {
      const title = cleanText(document.querySelector(".classifiedDetailTitle h1, h1")) || document.title;
      const price = parseDigits(cleanText(document.querySelector(".classifiedInfo h3")));
      const loc = Array.from(document.querySelectorAll(".classifiedInfo h2 a"))
        .map((a) => cleanText(a))
        .join(" / ");
      let listingDate = "";
      let kimden = "";
      let externalId = cleanText(document.querySelector("#classifiedId, .classifiedId"));
      const specs = [];
      document.querySelectorAll(".classifiedInfoList li").forEach((li) => {
        const k = cleanText(li.querySelector("strong")).toLowerCase();
        const v = cleanText(li.querySelector("span"));
        if (!k || !v) return;
        if (k.includes("ilan no") && !externalId) externalId = v.replace(/[^\d]/g, "");
        if (k.includes("ilan tarihi")) listingDate = v;
        if (k.includes("kimden")) kimden = v;
        if (k.includes("oda") || k.includes("m²")) specs.push(v);
      });
      if (!externalId) {
        const mId = location.pathname.match(/-(\d{7,12})(?:\/|$)/);
        if (mId) externalId = mId[1];
      }

      // Yayınlayan kişi / mağaza adı — geniş seçici taraması
      const storeName = firstText([
        ".user-info-store-name",
        ".storeInfo h3",
        ".store-name",
        ".classifiedUserContent .storeName",
        ".classifiedUserBox .storeName",
        "[class*='store-name']",
        "[class*='storeName']",
      ]);
      const personName = firstText([
        ".username-info-area h5",
        ".username-info-area",
        ".user-info-agent h3",
        ".user-info-agent",
        ".classifiedUserBox h5",
        ".classifiedUserBox h3",
        ".classifiedUserContent h5",
        ".classifiedUserContent h3",
        ".user-info-module h5",
        ".user-info-module h3",
        "[class*='user-info'] h5",
        "[class*='user-info'] h3",
        "[class*='UserInfo'] h5",
      ]);
      const advertiserName = [storeName, personName]
        .filter((v, idx, arr) => v && arr.indexOf(v) === idx)
        .join(" — ");

      // Telefon numarası — tüm iletişim/kullanıcı kutularında regex taraması
      let advertiserPhone = "";
      const phoneContainers = document.querySelectorAll(
        ".user-info-phones, dl.user-info-phones, #phoneInfoPart, .classifiedUserBox, .classifiedUserContent, .user-info-module, [class*='phone'], a[href^='tel:']"
      );
      for (const node of phoneContainers) {
        const txt = (node.getAttribute && node.getAttribute("href")) || cleanText(node);
        const candidate = cleanPhone(txt);
        if (candidate) {
          advertiserPhone = candidate;
          break;
        }
      }

      const sellerType = storeName || (kimden && !kimden.toLowerCase().includes("sahibinden"))
        ? (kimden || "Emlak Ofisi / Firma")
        : (kimden || "Sahibinden");

      // Tüm galeri fotoğrafları (en fazla 10)
      const gallerySet = new Set();
      document.querySelectorAll(
        ".classifiedDetailPhotos img, .classifiedDetailMainPhoto img, #classifiedDetailPhoto img, .thmbImg, label[for^='photo'] img, .swiper-slide img"
      ).forEach((im) => {
        const raw = im.getAttribute("data-big-img") || im.getAttribute("data-src") || im.getAttribute("src") || "";
        const up = upgradeSahibindenImg(raw);
        if (up) gallerySet.add(up);
      });
      const ogImg = document.querySelector("meta[property='og:image']");
      if (gallerySet.size === 0 && ogImg && ogImg.getAttribute("content")) {
        gallerySet.add(ogImg.getAttribute("content"));
      }
      const photoUrls = Array.from(gallerySet).slice(0, 10);

      items.push({
        url: absUrl(location.href),
        portal: "sahibinden",
        external_id: externalId,
        title,
        price,
        location_text: loc,
        listing_date: listingDate,
        specs_text: specs.join(" | "),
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
        const thumbImg = card.querySelector("img.list-view-image, .img-wrap img, img");
        const photoUrl = thumbImg ? (thumbImg.getAttribute("data-src") || thumbImg.getAttribute("src") || "") : "";
        items.push({
          url,
          portal: "hepsiemlak",
          external_id: mId ? mId[1] : "",
          title,
          price,
          location_text: locTxt,
          listing_date: dateTxt,
          specs_text: specs,
          photo_url: photoUrl.startsWith("http") ? photoUrl : "",
          photo_urls: photoUrl.startsWith("http") ? [photoUrl] : [],
          advertiser_name: firmTxt,
          advertiser_phone: "",
          seller_type: firmTxt ? "Emlak Ofisi / Firma" : "",
        });
      });
    } else {
      const h1 = document.querySelector("h1");
      if (h1) {
        const mId = location.pathname.match(/-(\d{6,12})(?:\/|$)/);
        const firmName = firstText([".firm-name", ".detail-company-name", ".owner-firm"]);
        const ownerName = firstText([".consultant-name", ".owner-name", ".detail-info-user-name", ".user-name"]);
        const advertiserName = [firmName, ownerName].filter(Boolean).join(" — ");
        let advertiserPhone = "";
        for (const pn of document.querySelectorAll(".phone-number, .detail-phone-number, a[href^='tel:']")) {
          const candidate = cleanPhone(cleanText(pn) || pn.getAttribute("href") || "");
          if (candidate) {
            advertiserPhone = candidate;
            break;
          }
        }
        const gSet = new Set();
        document.querySelectorAll(".detail-slider img, .swiper-slide img").forEach((im) => {
          const u = im.getAttribute("data-src") || im.getAttribute("src") || "";
          if (u.startsWith("http")) gSet.add(u);
        });
        const ogImg = document.querySelector("meta[property='og:image']");
        if (gSet.size === 0 && ogImg && ogImg.getAttribute("content")) {
          gSet.add(ogImg.getAttribute("content"));
        }
        const photoUrls = Array.from(gSet).slice(0, 10);
        items.push({
          url: absUrl(location.href),
          portal: "hepsiemlak",
          external_id: mId ? mId[1] : "",
          title: cleanText(h1),
          price: parseDigits(cleanText(document.querySelector(".fz24-text, .price"))),
          location_text: cleanText(document.querySelector(".detail-info-location")),
          listing_date: "",
          specs_text: "",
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
