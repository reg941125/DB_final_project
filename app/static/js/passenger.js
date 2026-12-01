(function () {
  const P = window.PAGE;
  const map = makeMap('map', P.mapData ? P.mapData.pickup : TAIPEI, 14);
  const $ = id => document.getElementById(id);

  // ---------- active request: show pickup / destination / live driver ----------
  if (P.mapData) {
    const pk = L.marker(P.mapData.pickup, { icon: pinIcon('#12a150', '上') }).addTo(map).bindTooltip('上車點');
    const ds = L.marker(P.mapData.dest, { icon: pinIcon('#d93025', '下') }).addTo(map).bindTooltip('目的地');
    L.polyline([P.mapData.pickup, P.mapData.dest], { color: '#0b6bff', weight: 4, opacity: .6, dashArray: '8 8' }).addTo(map);
    let drv = null;
    const setDriver = ll => {
      if (!ll) return;
      if (!drv) drv = L.marker(ll, { icon: carIcon('🚕'), zIndexOffset: 800 }).addTo(map).bindTooltip('您的司機', { permanent: true, direction: 'top' });
      else drv.setLatLng(ll);
    };
    setDriver(P.mapData.driver);
    const pts = [P.mapData.pickup, P.mapData.dest].concat(P.mapData.driver ? [P.mapData.driver] : []);
    map.fitBounds(L.latLngBounds(pts).pad(0.3));
    trackUser(map, () => {});
    poll('/api/passenger/state', d => setDriver(d.driver), 3000);
    return;
  }

  // ---------- new request: pick pickup / destination on the map ----------
  let mode = 'pickup';
  const pts = { pickup: null, dest: null };
  const markers = { pickup: null, dest: null };
  const cfg = {
    pickup: { color: '#12a150', label: '上', tip: '上車點(可拖曳)' },
    dest: { color: '#d93025', label: '下', tip: '目的地(可拖曳)' }
  };
  const hexLayer = L.layerGroup().addTo(map), drvLayer = L.layerGroup().addTo(map);

  function setMode(m) {
    mode = m;
    document.querySelectorAll('#mode button').forEach(b => b.classList.toggle('on', b.dataset.mode === m));
  }
  document.querySelectorAll('#mode button').forEach(b => b.onclick = () => setMode(b.dataset.mode));

  function setPoint(kind, ll, move) {
    pts[kind] = [ll[0], ll[1]];
    if (!markers[kind]) {
      markers[kind] = L.marker(ll, { icon: pinIcon(cfg[kind].color, cfg[kind].label), draggable: true })
        .addTo(map).bindTooltip(cfg[kind].tip);
      markers[kind].on('dragend', e => { const p = e.target.getLatLng(); setPoint(kind, [p.lat, p.lng]); });
    } else markers[kind].setLatLng(ll);
    if (move) map.panTo(ll);
    $(kind + '-txt').textContent = ll[0].toFixed(5) + ', ' + ll[1].toFixed(5);
    $(kind + '_lat').value = ll[0].toFixed(6); $(kind + '_lng').value = ll[1].toFixed(6);
    refreshSummary();
    if (kind === 'pickup') { loadHexes(); loadDrivers(); }
  }

  function refreshSummary() {
    const ok = pts.pickup && pts.dest;
    $('submit').disabled = !ok;
    if (!ok) { $('dist').textContent = '—'; $('fare').textContent = '—'; return; }
    const km = haversineKm(pts.pickup, pts.dest);
    $('dist').textContent = km.toFixed(2) + ' km';
    $('fare').textContent = '$' + Math.round(P.baseFare + P.perKm * km);
  }

  map.on('click', e => {
    setPoint(mode, [e.latlng.lat, e.latlng.lng]);
    if (mode === 'pickup' && !pts.dest) setMode('dest');
  });

  $('btn-locate').onclick = async () => {
    try { const ll = await getPosition(); setPoint('pickup', ll, true); map.setZoom(15); setMode('dest'); }
    catch (e) { toast('無法取得定位,請改用地圖點選'); }
  };
  $('preset-pickup').onclick = () => { const ll = P.places[$('preset').value]; setPoint('pickup', ll, true); };
  $('preset-dest').onclick = () => { const ll = P.places[$('preset').value]; setPoint('dest', ll); map.fitBounds(L.latLngBounds(Object.values(pts).filter(Boolean)).pad(.3)); };

  // H3 search area around pickup: ring 0..3 polygons (darker = searched first)
  let hexTimer;
  function loadHexes() {
    clearTimeout(hexTimer);
    hexTimer = setTimeout(async () => {
      if (!pts.pickup) return;
      const d = await (await fetch(`/api/hexes?lat=${pts.pickup[0]}&lng=${pts.pickup[1]}`)).json();
      hexLayer.clearLayers();
      d.cells.forEach(c => L.polygon(c.boundary, {
        color: '#0b6bff', weight: c.ring === 0 ? 2 : 1,
        fillColor: '#0b6bff', fillOpacity: [.22, .13, .08, .04][c.ring] || .03, interactive: false
      }).addTo(hexLayer));
    }, 150);
  }

  const driverMarkers = {};
  async function loadDrivers() {
    if (!pts.pickup) return;
    try {
      const d = await (await fetch(`/api/drivers?lat=${pts.pickup[0]}&lng=${pts.pickup[1]}`)).json();
      const seen = new Set();
      d.drivers.forEach(x => {
        seen.add(x.id);
        const tip = `司機 · 第 ${x.ring} 圈 · ${x.km} km`;
        if (driverMarkers[x.id]) { driverMarkers[x.id].setLatLng([x.lat, x.lng]).setTooltipContent(tip); }
        else driverMarkers[x.id] = L.marker([x.lat, x.lng], { icon: carIcon('🚗') }).addTo(drvLayer).bindTooltip(tip);
      });
      Object.keys(driverMarkers).forEach(id => { if (!seen.has(+id)) { drvLayer.removeLayer(driverMarkers[id]); delete driverMarkers[id]; } });
      const near = d.drivers.length ? Math.min(...d.drivers.map(x => x.ring)) : null;
      $('drivers-info').textContent = d.drivers.length
        ? `搜尋範圍內有 ${d.drivers.length} 位可接單司機(最近在第 ${near} 圈)`
        : '搜尋範圍(3 圈內)目前沒有可接單司機';
    } catch (e) { }
  }
  setInterval(loadDrivers, 4000);

  // blue dot = where the user is now; use it as the default pickup on first fix
  trackUser(map, (ll, first) => {
    if (first) {
      map.setView(ll, 15);
      if (!pts.pickup) { setPoint('pickup', ll); setMode('dest'); }
    }
  });
})();
