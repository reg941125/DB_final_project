(function () {
  const P = window.PAGE;
  const $ = id => document.getElementById(id);
  const map = makeMap('map', P.loc || TAIPEI, 14);
  const mobile = window.matchMedia('(max-width: 767px)');
  new ResizeObserver(() => map.invalidateSize({ debounceMoveend: true })).observe(map.getContainer());

  const recenterButton = $('btn-recenter');
  const gpsStatus = $('gps-status');
  const gpsDescription = $('gps-description');
  const tripTarget = P.trip && (P.trip.status === 'ongoing' ? P.trip.dest : P.trip.pickup);
  let me = P.loc;
  let myMarker = null;
  let tripLine = null;

  function placeMe(point) {
    me = point;
    if (!myMarker) {
      myMarker = L.marker(point, { icon: carIcon(true), zIndexOffset: 900 }).addTo(map)
        .bindTooltip('車輛位置', { direction: 'top' });
    } else {
      myMarker.setLatLng(point);
    }
    if (tripLine) tripLine.setLatLngs([point, tripTarget]);
    recenterButton.disabled = false;
    $('loc-txt').textContent = point.map(coord => coord.toFixed(5)).join(', ');
  }

  function setGpsState(status, description, tone) {
    gpsStatus.textContent = status;
    gpsStatus.className = 'badge ' + tone;
    gpsDescription.textContent = description;
  }

  function showGpsError(error) {
    const message = error.code === 1 ? '請在瀏覽器設定中允許定位'
      : !navigator.geolocation ? '此瀏覽器無法使用定位'
      : '暫時無法取得 GPS 位置';
    setGpsState('定位異常', message, 'failed');
  }

  async function sendLocation(point) {
    try {
      const response = await fetch('/api/driver/location', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ lat: point[0], lng: point[1] })
      });
      const data = await response.json();
      if (!response.ok || !data.ok) throw new Error('Location update failed');
      const updated = new Date();
      $('loc-updated').dateTime = updated.toISOString();
      $('loc-updated').textContent = updated.toLocaleTimeString('zh-TW', { hour12: false });
      return true;
    } catch {
      setGpsState('同步失敗', '暫時無法回報車輛位置', 'failed');
      return false;
    }
  }

  if (me) placeMe(me);
  recenterButton.addEventListener('click', () => {
    if (me) map.panTo(me);
  });

  const onlineForm = $('driver-go-online');
  if (onlineForm) {
    let locationReady = false;
    onlineForm.addEventListener('submit', async event => {
      if (locationReady) return;
      event.preventDefault();
      const button = onlineForm.querySelector('button');
      if (button.disabled) return;
      button.disabled = true;
      button.classList.add('is-loading');
      setGpsState('定位中', '正在取得 GPS 位置', 'pending');
      try {
        const point = await getPosition();
        placeMe(point);
        locationReady = await sendLocation(point);
      } catch (error) {
        showGpsError(error);
      } finally {
        button.disabled = false;
        button.classList.remove('is-loading');
      }
      if (locationReady) onlineForm.requestSubmit(button);
    });
  }

  function watchDriverPosition() {
    if (!navigator.geolocation) {
      showGpsError({});
      return;
    }
    let lastAttempt = 0;
    let sending = false;
    let gpsFixIsCurrent = false;
    navigator.geolocation.watchPosition(async position => {
      gpsFixIsCurrent = true;
      const point = [position.coords.latitude, position.coords.longitude];
      const isFirstLocation = !me;
      placeMe(point);
      if (isFirstLocation && !P.trip && !P.offers.length) map.panTo(point);
      if (sending || Date.now() - lastAttempt < 8000) return;
      sending = true;
      lastAttempt = Date.now();
      const synced = await sendLocation(point);
      if (synced && gpsFixIsCurrent) setGpsState('定位正常', '位置持續更新中', 'available');
      sending = false;
    }, error => {
      gpsFixIsCurrent = false;
      lastAttempt = 0;
      showGpsError(error);
    }, { enableHighAccuracy: true, maximumAge: 5000, timeout: 15000 });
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
    if (mobile.matches) map.getContainer().scrollIntoView({ block: 'start' });
  }));

  if (P.trip) {
    const t = P.trip;
    L.marker(t.pickup, { icon: pinIcon('pickup', '上') }).bindTooltip('上車點').addTo(group);
    L.marker(t.dest, { icon: pinIcon('destination', '下') }).bindTooltip('目的地').addTo(group);
    tripLine = L.polyline([me || tripTarget, tripTarget], { color: mapColor('warning'), weight: 4, opacity: .8 }).addTo(group);
    L.polyline([t.pickup, t.dest], { color: mapColor('blue'), weight: 3, dashArray: '6 8', opacity: .6 }).addTo(group);
  }
  const bounds = group.getBounds();
  if (bounds.isValid()) map.fitBounds(bounds.extend(me || bounds.getCenter()).pad(.3));
  else if (me) map.setView(me, 14);

  if (P.gps_active) watchDriverPosition();
  poll('/api/driver/state', null, 3000);
})();
