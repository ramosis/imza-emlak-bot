function clearWalkVisuals() {
  if (walkAnimId) {
    cancelAnimationFrame(walkAnimId);
    walkAnimId = null;
  }
  if (walkFlowLayer) {
    map.removeLayer(walkFlowLayer);
    walkFlowLayer = null;
  }
  if (isochroneLayer) {
    map.removeLayer(isochroneLayer);
    isochroneLayer = null;
  }
}

function animateWalkStreets(segments, maxDistM) {
  if (walkAnimId) {
    cancelAnimationFrame(walkAnimId);
    walkAnimId = null;
  }
  if (walkFlowLayer) {
    map.removeLayer(walkFlowLayer);
    walkFlowLayer = null;
  }
  if (!Array.isArray(segments) || !segments.length) return;

  walkFlowLayer = L.layerGroup().addTo(map);
  const maxD = Math.max(50, Number(maxDistM || 500));
  const durMs = Math.min(1800, Math.max(1050, 850 + maxD * 0.45));
  const useHalo = segments.length <= 1800;
  const items = segments.map((s) => ({
    lat1: s[0], lng1: s[1], lat2: s[2], lng2: s[3],
    d0: Number(s[4] || 0), d1: Math.max(Number(s[4] || 0) + 1, Number(s[5] || 1)),
    halo: null, layer: null, done: false,
  }));
  let idx = 0;
  const active = [];
  const t0 = performance.now();

  function step(now) {
    if (!walkFlowLayer) return;
    const p = Math.min(1, (now - t0) / durMs);
    const eased = 1 - Math.pow(1 - p, 1.85);
    const curD = eased * maxD;

    while (idx < items.length && items[idx].d0 <= curD) {
      const it = items[idx++];
      const ratio = Math.min(1, it.d0 / maxD);
      const coreCol = ratio < 0.45 ? "#0284c7" : (ratio < 0.8 ? "#0ea5e9" : "#2563eb");
      if (useHalo) {
        it.halo = L.polyline([[it.lat1, it.lng1], [it.lat1, it.lng1]], {
          renderer: walkCanvas,
          color: "#0c4a6e",
          weight: ratio < 0.5 ? 7.5 : 6.5,
          opacity: 0.36,
          interactive: false,
        }).addTo(walkFlowLayer);
      }
      it.layer = L.polyline([[it.lat1, it.lng1], [it.lat1, it.lng1]], {
        renderer: walkCanvas,
        color: coreCol,
        weight: ratio < 0.5 ? 4.4 : 3.6,
        opacity: 0.96,
        interactive: false,
      }).addTo(walkFlowLayer);
      active.push(it);
    }

    for (let i = active.length - 1; i >= 0; i--) {
      const it = active[i];
      if (curD >= it.d1 || p >= 1) {
        const fullCoords = [[it.lat1, it.lng1], [it.lat2, it.lng2]];
        if (it.halo) it.halo.setLatLngs(fullCoords);
        it.layer.setLatLngs(fullCoords);
        it.done = true;
        active.splice(i, 1);
      } else {
        const f = Math.max(0.05, Math.min(1, (curD - it.d0) / Math.max(1, it.d1 - it.d0)));
        const partCoords = [
          [it.lat1, it.lng1],
          [it.lat1 + f * (it.lat2 - it.lat1), it.lng1 + f * (it.lng2 - it.lng1)],
        ];
        if (it.halo) it.halo.setLatLngs(partCoords);
        it.layer.setLatLngs(partCoords);
      }
    }

    if (p < 1) {
      walkAnimId = requestAnimationFrame(step);
    } else {
      walkAnimId = null;
    }
  }

  walkAnimId = requestAnimationFrame(step);
}
