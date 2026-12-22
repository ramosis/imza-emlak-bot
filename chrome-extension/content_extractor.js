(() => {
  const host = location.hostname.toLowerCase();
  const cleanText = (el) => (el ? el.textContent.replace(/\s+/g, " ").trim() : "");
  const parseDigits = (txt) => {
    const d = (txt || "").replace(/[^\d]/g, "");
    return d ? parseInt(d, 10) : 0;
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
        items.push({
          url,
          portal: "sahibinden",
          external_id: tr.getAttribute("data-id") || "",
          title,
          price,
          location_text: locTxt,
          listing_date: dateTxt,
          specs_text: attrs,
        });
      });
    } else if (location.pathname.includes("/ilan/")) {
      const title = cleanText(document.querySelector(".classifiedDetailTitle h1")) || document.title;
      const priceEl = document.querySelector(".classifiedInfo h3");
      const price = parseDigits(cleanText(priceEl));
      const loc = Array.from(document.querySelectorAll(".classifiedInfo h2 a"))
        .map((a) => cleanText(a))
        .join(" / ");
      let listingDate = "";
      const specs = [];
      document.querySelectorAll(".classifiedInfoList li").forEach((li) => {
        const k = cleanText(li.querySelector("strong"));
        const v = cleanText(li.querySelector("span"));
        if (!k || !v) return;
        if (k.toLowerCase().includes("ilan tarihi")) listingDate = v;
        if (k.toLowerCase().includes("oda") || k.toLowerCase().includes("m²")) specs.push(v);
      });
      items.push({
        url: absUrl(location.href),
        portal: "sahibinden",
        external_id: "",
        title,
        price,
        location_text: loc,
        listing_date: listingDate,
        specs_text: specs.join(" | "),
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
        const specs = Array.from(card.querySelectorAll(".celly"))
          .map((s) => cleanText(s))
          .filter(Boolean)
          .slice(0, 3)
          .join(" | ");
        items.push({
          url,
          portal: "hepsiemlak",
          external_id: "",
          title,
          price,
          location_text: locTxt,
          listing_date: dateTxt,
          specs_text: specs,
        });
      });
    } else {
      const h1 = document.querySelector("h1");
      if (h1) {
        items.push({
          url: absUrl(location.href),
          portal: "hepsiemlak",
          external_id: "",
          title: cleanText(h1),
          price: parseDigits(cleanText(document.querySelector(".fz24-text, .price"))),
          location_text: cleanText(document.querySelector(".detail-info-location")),
          listing_date: "",
          specs_text: "",
        });
      }
    }
  }

  return { host, pageUrl: location.href, items };
})();
