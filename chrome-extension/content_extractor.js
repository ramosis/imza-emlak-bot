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
    const m = (txt || "").match(/(?:\+?90|0)?\s*\(?5\d{2}\)?[\s\-]?\d{3}[\s\-]?\d{2}[\s\-]?\d{2}|(?:\+?90|0)?\s*\(?\d{3}\)?[\s\-]?\d{3}[\s\-]?\d{2}[\s\-]?\d{2}/);
    return m ? m[0].replace(/\s+/g, " ").trim() : "";
  };
  const absUrl = (href) => {
    try {
      return new URL(href, location.origin).href.split("?")[0];
    } catch {
      return "";
    }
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
        const locTxt = cleanText(tr.querySelector("td.searchResultsLocationValue"));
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
          advertiser_name: "",
          advertiser_phone: "",
          seller_type: hasStore ? "Emlak Ofisi / Firma" : "",
        });
      });
    } else if (location.pathname.includes("/ilan/")) {
      const title = cleanText(document.querySelector(".classifiedDetailTitle h1")) || document.title;
      const price = parseDigits(cleanText(document.querySelector(".classifiedInfo h3")));
      const loc = Array.from(document.querySelectorAll(".classifiedInfo h2 a"))
        .map((a) => cleanText(a))
        .join(" / ");
      let listingDate = "";
      let kimden = "";
      const specs = [];
      document.querySelectorAll(".classifiedInfoList li").forEach((li) => {
        const k = cleanText(li.querySelector("strong")).toLowerCase();
        const v = cleanText(li.querySelector("span"));
        if (!k || !v) return;
        if (k.includes("ilan tarihi")) listingDate = v;
        if (k.includes("kimden")) kimden = v;
        if (k.includes("oda") || k.includes("m²")) specs.push(v);
      });

      const storeName = firstText([
        ".user-info-store-name",
        ".storeInfo h3",
        ".store-name",
        ".classifiedUserContent .storeName",
      ]);
      const personName = firstText([
        ".username-info-area h5",
        ".user-info-agent h3",
        ".classifiedUserBox h5",
        ".user-info-module h5",
      ]);
      const advertiserName = [storeName, personName].filter(Boolean).join(" — ") || "";

      const phoneNodes = document.querySelectorAll(
        ".user-info-phones dd, .user-info-phones span, dl.user-info-phones dd, #phoneInfoPart dd, a[href^='tel:']"
      );
      let advertiserPhone = "";
      for (const pn of phoneNodes) {
        const candidate = cleanPhone(cleanText(pn) || pn.getAttribute("href") || "");
        if (candidate) {
          advertiserPhone = candidate;
          break;
        }
      }

      const sellerType = storeName || (kimden && !kimden.toLowerCase().includes("sahibinden"))
        ? (kimden || "Emlak Ofisi / Firma")
        : (kimden || "Sahibinden");

      const mainImg = document.querySelector(".classifiedDetailMainPhoto img, #classifiedDetailPhoto img, .classifiedDetailPhotos img");
      const ogImg = document.querySelector("meta[property='og:image']");
      const detailPhoto = (mainImg && (mainImg.getAttribute("data-src") || mainImg.getAttribute("src"))) || (ogImg && ogImg.getAttribute("content")) || "";

      items.push({
        url: absUrl(location.href),
        portal: "sahibinden",
        external_id: "",
        title,
        price,
        location_text: loc,
        listing_date: listingDate,
        specs_text: specs.join(" | "),
        photo_url: detailPhoto.startsWith("http") ? detailPhoto : "",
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
          external_id: "",
          title,
          price,
          location_text: locTxt,
          listing_date: dateTxt,
          specs_text: specs,
          photo_url: photoUrl.startsWith("http") ? photoUrl : "",
          advertiser_name: firmTxt,
          advertiser_phone: "",
          seller_type: firmTxt ? "Emlak Ofisi / Firma" : "",
        });
      });
    } else {
      const h1 = document.querySelector("h1");
      if (h1) {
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
        const ogImg = document.querySelector("meta[property='og:image']");
        const dPhoto = (ogImg && ogImg.getAttribute("content")) || "";
        items.push({
          url: absUrl(location.href),
          portal: "hepsiemlak",
          external_id: "",
          title: cleanText(h1),
          price: parseDigits(cleanText(document.querySelector(".fz24-text, .price"))),
          location_text: cleanText(document.querySelector(".detail-info-location")),
          listing_date: "",
          specs_text: "",
          photo_url: dPhoto.startsWith("http") ? dPhoto : "",
          advertiser_name: advertiserName,
          advertiser_phone: advertiserPhone,
          seller_type: firmName ? "Emlak Ofisi / Firma" : "Sahibinden",
        });
      }
    }
  }

  return { host, pageUrl: location.href, items };
})();
