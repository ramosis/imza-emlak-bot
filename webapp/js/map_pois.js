function renderPoiBar() {
  const bar = document.getElementById("poi-bar");
  if (!showPois) {
    bar.classList.add("hidden");
    return;
  }
  bar.classList.remove("hidden");
  const cats = Object.entries(poiMeta || {});
  bar.innerHTML = cats.map(([k, m]) => {
    const on = activePoiCats.has(k);
    return `<button type="button" class="poi-chip-btn ${on ? "on" : ""}" data-cat="${esc(k)}">${esc(m.icon)} ${esc(m.label.split("&")[0].trim())}</button>`;
  }).join("");
  bar.querySelectorAll(".poi-chip-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const cat = btn.getAttribute("data-cat");
      if (activePoiCats.has(cat)) activePoiCats.delete(cat);
      else activePoiCats.add(cat);
      renderPoiBar();
      renderPoiMarkers();
    });
  });
}

function renderPoiMarkers() {
  poiLayer.clearLayers();
  if (!showPois || !allPoisData.length) return;
  const b = map.getBounds().pad(0.15);
  allPoisData.forEach((p) => {
    if (!activePoiCats.has(p.cat)) return;
    if (!b.contains([p.lat, p.lng])) return;
    const m = poiMeta[p.cat] || { icon: "📍", color: "#38bdf8", label: p.cat };
    const ic = L.divIcon({
      className: "",
      iconSize: [22, 22],
      iconAnchor: [11, 11],
      html: `<div class="poi-badge" style="border:2px solid ${m.color};">${m.icon}</div>`,
    });
    L.marker([p.lat, p.lng], { icon: ic, pane: "poiPane" })
      .bindPopup(`<b>${esc(m.icon)} ${esc(p.name)}</b><br/><span style="color:#64748b;">${esc(m.label)}</span>`)
      .addTo(poiLayer);
  });
}

map.on("moveend", () => {
  if (showPois) renderPoiMarkers();
});

document.getElementById("btn-pois").addEventListener("click", async (e) => {
  showPois = !showPois;
  e.target.classList.toggle("active", showPois);
  if (showPois && !allPoisData.length) {
    if (!apiKey) {
      document.getElementById("auth-overlay").classList.remove("hidden");
      showPois = false;
      e.target.classList.remove("active");
      return;
    }
    try {
      const resp = await fetch("/api/pois", { headers: { "X-Api-Key": apiKey } });
      const data = await resp.json();
      allPoisData = data.pois || [];
      poiMeta = data.categories || {};
      activePoiCats = new Set(Object.keys(poiMeta));
    } catch (err) {
      showToast("❌ Çevre odakları yüklenemedi");
      showPois = false;
      e.target.classList.remove("active");
      return;
    }
  }
  renderPoiBar();
  renderPoiMarkers();
});
