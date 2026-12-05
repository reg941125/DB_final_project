(function () {
  const P = window.PAGE;
  const $ = id => document.getElementById(id);
  const map = makeMap('map', P.loc || TAIPEI, 14);

  // ---------- my position: draggable marker (simulate) + GPS ----------
  let me = P.loc ? [P.loc[0], P.loc[1]] : null;
  let myMarker = null, lastSent = 0;

  function placeMe(ll, pan) {
    me = [ll[0], ll[1]];
    if (!myMarker) {
      myMarker = L.marker(ll, { icon: carIcon(true), draggable: true, zIndexOffset: 900 }).addTo(map)
        .bindTooltip('我的位置(可拖曳,再按「更新位置」)', { direction: 'top' });
      myMarker.on('dragend', e => { const p = e.target.getLatLng(); me = [p.lat, p.lng]; $('dirty').hidden = false; });
    } else myMarker.setLatLng(ll);
    if (pan) map.panTo(ll);
    $('loc-txt').textContent = ll[0].toFixed(5) + ', ' + ll[1].toFixed(5);
  }
  async function sendLocation(ll, silent) {
    try {
      const response = await fetch('/api/driver/location', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ lat: ll[0], lng: ll[1] })
      });
      const data = await response.json();
      if (!data.ok) {
        toast(data.error || '更新失敗');
        return;
      }
      lastSent = Date.now();
      $('dirty').hidden = true;
      if (!silent) toast('位置已更新');
    } catch {
      if (!silent) toast('無法更新位置，請稍後再試');
    }
  }
  if (me) placeMe(me);

  async function withLocationControl(button, action) {
    button.disabled = true;
    button.classList.add('is-loading');
    try {
      await action();
    } finally {
      button.disabled = false;
      button.classList.remove('is-loading');
    }
  }

  $('btn-gps').onclick = () => withLocationControl($('btn-gps'), async () => {
    let ll;
    try {
      ll = await getPosition();
    } catch {
      toast('無法取得定位，請允許瀏覽器存取位置');
      return;
    }
    placeMe(ll, true);
    map.setZoom(15);
    await sendLocation(ll);
  });
  $('btn-update').onclick = () => {
    if (me) withLocationControl($('btn-update'), () => sendLocation(me));
    else toast('請先在地圖設定位置');
  };
  map.on('click', e => { placeMe([e.latlng.lat, e.latlng.lng]); $('dirty').hidden = false; });

  // optional: continuously report real GPS position (every >= 8 s)
  let watchId = null;
  function setAuto(on) {
    localStorage.setItem('autoGps', on ? '1' : '');
    if (on && watchId === null) {
      watchId = trackUser(map, ll => {
        placeMe(ll);
        if (Date.now() - lastSent > 8000) sendLocation(ll, true);
      });
    } else if (!on && watchId !== null) { navigator.geolocation.clearWatch(watchId); watchId = null; }
  }
  $('auto-gps').checked = !!localStorage.getItem('autoGps');
  $('auto-gps').onchange = e => setAuto(e.target.checked);
  if ($('auto-gps').checked) setAuto(true);
  else if (!me) { // no stored location yet: show the blue dot once, centre the map on it
    getPosition().then(ll => { map.setView(ll, 15); L.marker(ll, { icon: meIcon, interactive: false }).addTo(map); }).catch(() => { });
  }

  // ---------- offers & current trip on the map ----------
  const group = L.featureGroup().addTo(map);

  P.offers.forEach(o => {
    const g = L.featureGroup();
    L.marker(o.pickup, { icon: pinIcon('pickup', '上') }).bindTooltip('上車點').addTo(g);
    L.marker(o.dest, { icon: pinIcon('destination', '下') }).bindTooltip('下車點').addTo(g);
    L.polyline([o.pickup, o.dest], { color: mapColor('blue'), weight: 3, dashArray: '6 8', opacity: .7 }).addTo(g);
    g.addTo(group);
  });
  document.querySelectorAll('.offer-map').forEach(button => button.addEventListener('click', () => {
    const el = button.closest('.offer');
    document.querySelectorAll('.offer').forEach(x => x.classList.toggle('focus', x === el));
    const o = P.offers.find(x => x.id == el.dataset.id);
    const pts = [o.pickup, o.dest].concat(me ? [me] : []);
    map.fitBounds(L.latLngBounds(pts).pad(.3));
  }));

  if (P.trip) {
    const t = P.trip;
    L.marker(t.pickup, { icon: pinIcon('pickup', '上') }).bindTooltip('上車點').addTo(group);
    L.marker(t.dest, { icon: pinIcon('destination', '下') }).bindTooltip('目的地').addTo(group);
    const target = t.status === 'ongoing' ? t.dest : t.pickup;
    if (me) L.polyline([me, target], { color: mapColor('warning'), weight: 4, opacity: .8 }).addTo(group);
    L.polyline([t.pickup, t.dest], { color: mapColor('blue'), weight: 3, dashArray: '6 8', opacity: .6 }).addTo(group);
  }
  const bounds = group.getBounds();
  if (bounds.isValid()) map.fitBounds(bounds.extend(me || bounds.getCenter()).pad(.3));
  else if (me) map.setView(me, 14);

  poll('/api/driver/state', null, 3000);
})();
