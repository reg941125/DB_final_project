(function () {
  const P = window.PAGE;
  const $ = id => document.getElementById(id);
  const map = makeMap('map', P.loc || TAIPEI, 14);

  // ---------- my position: draggable marker (simulate) + GPS ----------
  let me = P.loc ? [P.loc[0], P.loc[1]] : null;
  let myMarker = null, gpsDot = null, lastSent = 0;

  function placeMe(ll, pan) {
    me = [ll[0], ll[1]];
    if (!myMarker) {
      myMarker = L.marker(ll, { icon: carIcon('🚕'), draggable: true, zIndexOffset: 900 }).addTo(map)
        .bindTooltip('我的位置(可拖曳,再按「更新位置」)', { direction: 'top' });
      myMarker.on('dragend', e => { const p = e.target.getLatLng(); me = [p.lat, p.lng]; $('dirty').style.display = 'block'; });
    } else myMarker.setLatLng(ll);
    if (pan) map.panTo(ll);
    $('loc-txt').textContent = ll[0].toFixed(5) + ', ' + ll[1].toFixed(5);
  }
  async function sendLocation(ll, silent) {
    const r = await fetch('/api/driver/location', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ lat: ll[0], lng: ll[1] })
    });
    const d = await r.json();
    if (d.ok) { lastSent = Date.now(); $('dirty').style.display = 'none'; if (!silent) toast('位置已更新'); }
    else toast(d.error || '更新失敗');
    return d.ok;
  }
  if (me) placeMe(me);

  $('btn-gps').onclick = async () => {
    try { const ll = await getPosition(); placeMe(ll, true); map.setZoom(15); await sendLocation(ll); }
    catch (e) { toast('無法取得定位,請允許瀏覽器存取位置'); }
  };
  $('btn-update').onclick = () => me && sendLocation(me);
  map.on('click', e => { placeMe([e.latlng.lat, e.latlng.lng]); $('dirty').style.display = 'block'; });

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
    getPosition().then(ll => { map.setView(ll, 15); gpsDot = L.marker(ll, { icon: meIcon, interactive: false }).addTo(map); }).catch(() => { });
  }

  // ---------- offers & current trip on the map ----------
  const group = L.featureGroup().addTo(map);
  const offerLayers = {};
  P.offers.forEach((o, i) => {
    const g = L.featureGroup();
    L.marker(o.pickup, { icon: pinIcon('#12a150', i + 1) }).bindTooltip(`#${o.id} 上車點`).addTo(g);
    L.marker(o.dest, { icon: pinIcon('#d93025', i + 1) }).bindTooltip(`#${o.id} 目的地`).addTo(g);
    L.polyline([o.pickup, o.dest], { color: '#0b6bff', weight: 3, dashArray: '6 8', opacity: .7 }).addTo(g);
    g.addTo(group); offerLayers[o.id] = g;
  });
  document.querySelectorAll('.offer').forEach(el => el.addEventListener('click', ev => {
    if (ev.target.closest('button,select')) return;
    document.querySelectorAll('.offer').forEach(x => x.classList.toggle('focus', x === el));
    const o = P.offers.find(x => x.id == el.dataset.id);
    const pts = [o.pickup, o.dest].concat(me ? [me] : []);
    map.fitBounds(L.latLngBounds(pts).pad(.3));
  }));

  if (P.trip) {
    const t = P.trip;
    L.marker(t.pickup, { icon: pinIcon('#12a150', '上') }).bindTooltip('上車點').addTo(group);
    L.marker(t.dest, { icon: pinIcon('#d93025', '下') }).bindTooltip('目的地').addTo(group);
    const target = t.status === 'ongoing' ? t.dest : t.pickup;
    if (me) L.polyline([me, target], { color: '#e8890c', weight: 4, opacity: .8 }).addTo(group);
    L.polyline([t.pickup, t.dest], { color: '#0b6bff', weight: 3, dashArray: '6 8', opacity: .6 }).addTo(group);
  }
  const bounds = group.getBounds();
  if (bounds.isValid()) map.fitBounds(bounds.extend(me || bounds.getCenter()).pad(.3));
  else if (me) map.setView(me, 14);

  poll('/api/driver/state', null, 3000);
})();
