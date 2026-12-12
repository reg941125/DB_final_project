(function () {
  const P = window.PAGE;
  const map = makeMap('map', P.mapData ? P.mapData.pickup : TAIPEI, 14);
  new ResizeObserver(() => map.invalidateSize({ debounceMoveend: true })).observe(map.getContainer());
  const $ = id => document.getElementById(id);
  const overlay = window.matchMedia('(min-width: 1051px)');
  const mobile = window.matchMedia('(max-width: 767px)');
  // On phones the map fills the screen: keep points clear of the nav bar above and the card stack below.
  function mobileInsets() {
    const box = map.getContainer().getBoundingClientRect();
    const nav = document.querySelector('.topbar').getBoundingClientRect();
    const cards = document.querySelector('.map-controls').getBoundingClientRect();
    return { top: Math.max(0, nav.bottom - box.top), bottom: Math.max(0, box.bottom - cards.top) };
  }
  function fitPoints(points) {
    const inset = mobile.matches ? mobileInsets() : null;
    map.fitBounds(L.latLngBounds(points).pad(.25), {
      paddingTopLeft: [24, inset ? inset.top + 48 : 24],
      paddingBottomRight: [overlay.matches ? 392 : 24, inset ? inset.bottom + 16 : 88],
      maxZoom: 16,
      animate: false
    });
  }
  function focusPoint(point, zoom = map.getZoom()) {
    map.setView(point, zoom, { animate: false });
    if (overlay.matches) map.panBy([188, 0], { animate: false });
    else if (mobile.matches) {
      const inset = mobileInsets();
      map.panBy([0, Math.round((inset.bottom - inset.top) / 2)], { animate: false });
    }
  }


  // ---------- active request: show pickup / destination / live driver ----------
  if (P.mapData) {
    L.marker(P.mapData.pickup, { icon: pinIcon('pickup', '上') }).addTo(map).bindTooltip('上車點');
    L.marker(P.mapData.dest, { icon: pinIcon('destination', '下') }).addTo(map).bindTooltip('目的地');
    L.polyline([P.mapData.pickup, P.mapData.dest], { color: mapColor('blue'), weight: 4, opacity: .6, dashArray: '8 8' }).addTo(map);
    let drv = null;
    const setDriver = ll => {
      if (!ll) {
        if (drv) drv.remove();
        drv = null;
        return;
      }
      if (!drv) drv = L.marker(ll, { icon: carIcon(true), zIndexOffset: 800 }).addTo(map).bindTooltip('您的司機', { permanent: true, direction: 'top' });
      else drv.setLatLng(ll);
    };
    setDriver(P.mapData.driver);
    const pts = [P.mapData.pickup, P.mapData.dest].concat(P.mapData.driver ? [P.mapData.driver] : []);
    fitPoints(pts);
    overlay.addEventListener('change', () => fitPoints(pts));
    trackUser(map, () => {});
    if (!$('no-drivers')) {
      const url = new URL(window.location.href);
      url.searchParams.set('ride', P.requestId);
      window.history.replaceState(window.history.state, '', url);
      const startPolling = () => poll('/api/passenger/state', d => setDriver(d.driver), 3000, P.stateSig);
      if ($('matching-notifications')?.hidden) {
        document.addEventListener('matching-intro-complete', startPolling, { once: true });
      } else {
        startPolling();
      }
    }
    return;
  }

  // ---------- new request: pick pickup / destination on the map ----------
  focusPoint(TAIPEI);
  const pts = { pickup: null, dest: null };
  const markers = { pickup: null, dest: null };
  overlay.addEventListener('change', () => {
    const points = Object.values(pts).filter(Boolean);
    if (points.length) fitPoints(points);
    else focusPoint(TAIPEI);
  });
  const cfg = {
    pickup: { kind: 'pickup', label: '上', tip: '上車點(可拖曳)' },
    dest: { kind: 'destination', label: '下', tip: '目的地(可拖曳)' }
  };
  const hexLayer = L.layerGroup().addTo(map);
  const mapHint = $('map-point-hint');
  const nearbyButton = $('check-nearby');
  const nearbyResult = $('nearby-result');
  let pickupRevision = 0;
  let checkingNearby = false;
  let highlightedButton = null;
  function clearHighlight() {
    highlightedButton?.setAttribute('aria-pressed', 'false');
    highlightedButton = null;
    mapHint.hidden = true;
  }
  function clearHighlightOutsideSelection(event) {
    if (!highlightedButton || highlightedButton.contains(event.target)) return;
    if (highlightedButton.dataset.mapPoint && $('map').contains(event.target)) return;
    clearHighlight();
  }
  document.addEventListener('pointerdown', clearHighlightOutsideSelection, true);
  document.addEventListener('focusin', clearHighlightOutsideSelection);
  document.querySelectorAll('.booking-point-actions button').forEach(button => {
    button.addEventListener('click', () => {
      clearHighlight();
      highlightedButton = button;
      button.setAttribute('aria-pressed', 'true');
      if (mobile.matches && button.dataset.mapPoint) {
        mapHint.hidden = false;
        mapHint.textContent = button.dataset.mapPoint === 'pickup' ? '點選地圖設定出發點' : '點選地圖設定目的地';
      }
    });
  });

  function setPoint(kind, ll) {
    pts[kind] = [ll[0], ll[1]];
    if (!markers[kind]) {
      markers[kind] = L.marker(ll, { icon: pinIcon(cfg[kind].kind, cfg[kind].label), draggable: true })
        .addTo(map).bindTooltip(cfg[kind].tip);
      markers[kind].on('dragend', e => { const p = e.target.getLatLng(); setPoint(kind, [p.lat, p.lng]); });
    } else markers[kind].setLatLng(ll);
    const preset = Object.keys(P.places).find(name => {
      const [lat, lng] = P.places[name];
      return lat === ll[0] && lng === ll[1];
    });
    const location = preset || ll[0].toFixed(5) + ', ' + ll[1].toFixed(5);
    const select = $(kind + '-preset');
    if (preset) {
      select.value = preset;
    } else {
      const coordinate = select.querySelector('[data-coordinate]');
      coordinate.textContent = location;
      coordinate.selected = true;
    }
    $(kind + '-txt').textContent = location;
    $(kind + '_lat').value = ll[0].toFixed(6); $(kind + '_lng').value = ll[1].toFixed(6);
    refreshSummary();
    if (kind === 'pickup') {
      pickupRevision += 1;
      $('search-id').value = '';
      nearbyResult.hidden = true;
      nearbyButton.disabled = checkingNearby;
      loadHexes();
    }
  }

  nearbyButton.addEventListener('click', async () => {
    if (!pts.pickup || checkingNearby) return;
    const revision = pickupRevision;
    const [lat, lng] = [$('pickup_lat').value, $('pickup_lng').value].map(Number);
    checkingNearby = true;
    nearbyButton.disabled = true;
    $('submit').disabled = true;
    nearbyResult.textContent = '正在查看附近司機…';
    nearbyResult.hidden = false;

    try {
      const response = await fetch('/api/passenger/nearby', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ lat, lng })
      });
      if (!response.ok) throw new Error('Nearby search failed');
      const data = await response.json();
      if (revision !== pickupRevision) return;
      $('search-id').value = data.search_id;
      nearbyResult.textContent = data.candidate_count
        ? `搜尋範圍內有 ${data.candidate_count} 位可接單司機`
        : '搜尋範圍內目前沒有可接單司機';
    } catch {
      if (revision === pickupRevision) nearbyResult.textContent = '無法查看附近司機，請稍後再試。';
    } finally {
      checkingNearby = false;
      nearbyButton.disabled = !pts.pickup;
      refreshSummary();
    }
  });

  function refreshSummary() {
    const ok = pts.pickup && pts.dest;
    $('submit').disabled = !ok || checkingNearby;
    if (!ok) { $('dist').textContent = '—'; $('fare').textContent = '—'; return; }
    const km = haversineKm(pts.pickup, pts.dest);
    $('dist').textContent = km.toFixed(2) + ' km';
    $('fare').textContent = 'NT$' + Math.round(P.baseFare + P.perKm * km);
  }

  map.on('click', e => {
    const kind = highlightedButton?.dataset.mapPoint;
    if (!kind) return;
    const button = highlightedButton;
    setPoint(kind, [e.latlng.lat, e.latlng.lng]);
    clearHighlight();
    if (mobile.matches) {
      button.focus({ preventScroll: true });
      button.closest('fieldset').scrollIntoView({ block: 'nearest' });
    }
  });

  document.querySelectorAll('[data-locate-point]').forEach(button => {
    button.onclick = async () => {
      try {
        const ll = await getPosition();
        setPoint(button.dataset.locatePoint, ll);
        if (pts.pickup && pts.dest) fitPoints([pts.pickup, pts.dest]);
        else focusPoint(ll, 15);
      } catch {
        toast('無法取得定位，請改用地圖選點。');
      }
    };
  });
  for (const kind of ['pickup', 'dest']) {
    $(kind + '-preset').onchange = event => {
      clearHighlight();
      const select = event.currentTarget;
      setPoint(kind, P.places[select.value]);
      fitPoints(Object.values(pts).filter(Boolean));
    };
  }

  // H3 search area around pickup: ring 0..3 polygons (darker = searched first)
  let hexTimer;
  function loadHexes() {
    clearTimeout(hexTimer);
    hexTimer = setTimeout(async () => {
      if (!pts.pickup) return;
      const d = await (await fetch(`/api/hexes?lat=${pts.pickup[0]}&lng=${pts.pickup[1]}`)).json();
      hexLayer.clearLayers();
      d.cells.forEach(c => L.polygon(c.boundary, {
        color: mapColor('blue'), weight: c.ring === 0 ? 2 : 1,
        fillColor: mapColor('blue'), fillOpacity: [.16, .095, .055, .025][c.ring] || .03, interactive: false
      }).addTo(hexLayer));
    }, 150);
  }

  // blue dot = where the user is now; use it as the default pickup on first fix
  trackUser(map, (ll, first) => {
    if (first) {
      focusPoint(ll, 15);
      if (!pts.pickup) setPoint('pickup', ll);
    }
  });
})();
