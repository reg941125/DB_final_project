// Shared map helpers (Leaflet + OpenStreetMap tiles, no API key needed).
const TAIPEI = [25.0330, 121.5654];

function makeMap(id, center, zoom) {
  const map = L.map(id, { zoomControl: true }).setView(center || TAIPEI, zoom || 14);
  L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
    maxZoom: 19,
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'
  }).addTo(map);
  return map;
}

function pinIcon(color, label) {
  return L.divIcon({
    className: '', iconSize: [30, 30], iconAnchor: [15, 30],
    html: `<div class="pin" style="background:${color}"><span>${label || ''}</span></div>`
  });
}
const carIcon = (emoji) => L.divIcon({
  className: '', iconSize: [26, 26], iconAnchor: [13, 13], html: `<div class="car">${emoji || '🚗'}</div>`
});
const meIcon = L.divIcon({ className: '', iconSize: [16, 16], iconAnchor: [8, 8], html: '<div class="me-dot"></div>' });

function haversineKm(a, b) {
  const R = 6371.0088, rad = Math.PI / 180;
  const dp = (b[0] - a[0]) * rad, dl = (b[1] - a[1]) * rad;
  const h = Math.sin(dp / 2) ** 2 + Math.cos(a[0] * rad) * Math.cos(b[0] * rad) * Math.sin(dl / 2) ** 2;
  return 2 * R * Math.asin(Math.sqrt(h));
}

function toast(msg) {
  const t = document.createElement('div');
  t.className = 'toast'; t.textContent = msg; document.body.appendChild(t);
  setTimeout(() => t.remove(), 2600);
}

// Show the browser's GPS position as a blue dot. cb(latlng, first) is called on every fix.
function trackUser(map, cb) {
  if (!navigator.geolocation) { toast('此瀏覽器不支援定位'); return null; }
  let dot = null, ring = null, first = true;
  return navigator.geolocation.watchPosition(pos => {
    const ll = [pos.coords.latitude, pos.coords.longitude];
    if (!dot) {
      dot = L.marker(ll, { icon: meIcon, zIndexOffset: 500, interactive: false }).addTo(map);
      ring = L.circle(ll, { radius: pos.coords.accuracy, weight: 1, color: '#1a73e8', fillOpacity: .08 }).addTo(map);
    } else { dot.setLatLng(ll); ring.setLatLng(ll); ring.setRadius(pos.coords.accuracy); }
    cb && cb(ll, first); first = false;
  }, err => toast('無法取得定位:' + (err.code === 1 ? '請允許瀏覽器存取位置' : err.message)),
  { enableHighAccuracy: true, maximumAge: 5000, timeout: 15000 });
}

function getPosition() {
  return new Promise((res, rej) => navigator.geolocation
    ? navigator.geolocation.getCurrentPosition(p => res([p.coords.latitude, p.coords.longitude]), rej,
        { enableHighAccuracy: true, timeout: 15000 })
    : rej(new Error('no geolocation')));
}

// Poll a JSON endpoint; calls onData(data). Reloads the page when `sig` changes.
function poll(url, onData, ms) {
  let base = null;
  async function tick() {
    try {
      const d = await (await fetch(url, { credentials: 'same-origin' })).json();
      if (base === null) base = d.sig;
      else if (d.sig !== base) return location.reload();
      onData && onData(d);
    } catch (e) { /* transient network error: try again next tick */ }
  }
  tick(); return setInterval(tick, ms || 4000);
}
