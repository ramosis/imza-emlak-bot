const qsParams = new URLSearchParams(location.search);
let apiKey = (qsParams.get("key") || localStorage.getItem("imza_map_key") || "").trim();
if (qsParams.get("key")) {
  localStorage.setItem("imza_map_key", apiKey);
}

let selectedLat = 0;
let selectedLng = 0;
let showHeat = false;
let showPins = true;
let presentMode = false;
let lastResult = null;
let nbPopulated = false;

const map = L.map("map", { zoomControl: true }).setView([39.4242, 29.9833], 13);
const osmLayer = L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
  attribution: "&copy; OpenStreetMap",
  maxZoom: 19,
}).addTo(map);
const satLayer = L.tileLayer(
  "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
  { attribution: "Tiles &copy; Esri", maxZoom: 19 }
);
const satLabels = L.tileLayer(
  "https://server.arcgisonline.com/ArcGIS/rest/services/Reference/World_Boundaries_and_Places/MapServer/tile/{z}/{y}/{x}",
  { maxZoom: 19, opacity: 0.9 }
);
let satOn = false;
let currentLayerMode = "price";
let cellLayer = L.layerGroup().addTo(map);

let targetMarker = null;
let radiusCircle = null;
let isochroneLayer = null;
let walkFlowLayer = null;
let walkAnimId = null;
const walkShadowPane = map.createPane("walkShadowPane");
walkShadowPane.style.zIndex = 385;
const walkStreetPane = map.createPane("walkStreetPane");
walkStreetPane.style.zIndex = 390;
const walkCanvas = L.canvas({ pane: "walkStreetPane", padding: 0.5 });
const poiPane = map.createPane("poiPane");
poiPane.style.zIndex = 395;
let showPois = false;
let allPoisData = [];
let poiMeta = {};
let activePoiCats = new Set();
let poiLayer = L.layerGroup().addTo(map);
let pinsLayer = L.layerGroup().addTo(map);
let heatLayer = null;

function esc(s) {
  return String(s == null ? "" : s)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function fmtTL(n) {
  return Number(n || 0).toLocaleString("tr-TR") + " TL";
}

function showToast(msg) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.classList.remove("hidden");
  clearTimeout(window._tt);
  window._tt = setTimeout(() => el.classList.add("hidden"), 2400);
}

function setTargetPoint(lat, lng, shouldRun = true) {
  selectedLat = Number(lat.toFixed(6));
  selectedLng = Number(lng.toFixed(6));
  if (targetMarker) map.removeLayer(targetMarker);
  if (radiusCircle) { map.removeLayer(radiusCircle); radiusCircle = null; }
  clearWalkVisuals();
  targetMarker = L.circleMarker([selectedLat, selectedLng], {
    radius: 9,
    color: "#0e1116",
    weight: 2.5,
    fillColor: "#c9a45c",
    fillOpacity: 1,
  }).addTo(map).bindTooltip("🎯 Hedef Konum", { direction: "top" });
  const rad = parseInt(document.getElementById("f-radius").value || "500", 10);
  const dMode = document.getElementById("f-dist-mode").value;
  radiusCircle = L.circle([selectedLat, selectedLng], {
    radius: rad,
    color: "#c9a45c",
    weight: 2,
    dashArray: "6 6",
    fillColor: "#c9a45c",
    fillOpacity: 0.10,
  }).addTo(map);
  document.getElementById("map-hint").textContent = `🎯 Hedef: ${selectedLat.toFixed(4)}, ${selectedLng.toFixed(4)} • ${rad}m ${dMode === "local_walking" ? "🚶 yerel sokak ağı" : (dMode === "walking" ? "🌐 online yürüyüş ağı" : "⭕ kuş uçuşu")}`;
  if (shouldRun) runValuation();
}

map.on("click", (e) => {
  document.getElementById("f-nb").value = "";
  setTargetPoint(e.latlng.lat, e.latlng.lng, true);
});

function fmtM2Line(m2, donum, land) {
  const a = `${Number(m2).toLocaleString("tr-TR")} TL/m²`;
  return land && donum ? `${a}<br/>${Number(donum).toLocaleString("tr-TR")} TL/dönüm` : a;
}

function fmtSqmBadge(item, isLandItem) {
  if (!item || !item.sqm) return "-";
  if (isLandItem || item.sqm_kind === "land") return `${item.sqm} m²`;
  if (item.sqm_kind === "net") return `${item.sqm} m² Net`;
  if (item.sqm_kind === "est_net") {
    return item.gross_sqm ? `${item.sqm} m² Net* (Brüt ${item.gross_sqm})` : `${item.sqm} m² Net*`;
  }
  if (item.sqm_kind === "gross") return `${item.sqm} m² Brüt`;
  if (item.sqm_kind === "est_gross") {
    return item.net_sqm ? `${item.sqm} m² Brüt* (Net ${item.net_sqm})` : `${item.sqm} m² Brüt*`;
  }
  return `${item.sqm} m²`;
}
