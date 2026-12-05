// Shared map helpers (Leaflet + OpenStreetMap tiles, no API key needed).
const TAIPEI = [25.0330, 121.5654];

function makeMap(id, center, zoom) {
  const map = L.map(id, { zoomControl: true }).setView(center || TAIPEI, zoom || 14);
  const tiles = L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
    maxZoom: 19,
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'
  });
  const message = document.createElement('div');
  message.className = 'notice map-notice';
  message.hidden = true;
  message.setAttribute('role', 'status');
  message.textContent = '底圖暫時無法載入，仍可使用地圖標記。';
  map.getContainer().after(message);
  let loadedTile = false;
  tiles.on('loading', () => { loadedTile = false; });
  tiles.on('tileload', () => {
    loadedTile = true;
    message.hidden = true;
  });
  tiles.on('load', () => { message.hidden = loadedTile; });
  tiles.addTo(map);
  return map;
}

function pinIcon(kind, label) {
  return L.divIcon({
    className: '', iconSize: [30, 30], iconAnchor: [15, 30],
    html: `<div class="pin pin-${kind}"><span>${label || ''}</span></div>`
  });
}
const mapColor = name => getComputedStyle(document.documentElement).getPropertyValue('--' + name).trim();
const iconsUrl = new URL('../icons.svg', document.currentScript.src).href;
const carIcon = (assigned = false) => L.divIcon({
  className: '', iconSize: [32, 32], iconAnchor: [16, 16],
  html: `<div class="car ${assigned ? 'car-assigned' : ''}"><svg class="icon" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><use href="${iconsUrl}#car"></use></svg></div>`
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
  t.className = 'toast';
  t.setAttribute('role', 'status');
  t.textContent = msg;
  document.body.appendChild(t);
  setTimeout(() => t.classList.add('toast-leave'), 2800);
  setTimeout(() => t.remove(), 3000);
}

// Show the browser's GPS position as a blue dot. cb(latlng, first) is called on every fix.
function trackUser(map, cb) {
  if (!navigator.geolocation) { toast('此瀏覽器不支援定位'); return null; }
  let dot = null, ring = null, first = true;
  return navigator.geolocation.watchPosition(pos => {
    const ll = [pos.coords.latitude, pos.coords.longitude];
    if (!dot) {
      dot = L.marker(ll, { icon: meIcon, zIndexOffset: 500, interactive: false }).addTo(map);
      ring = L.circle(ll, { radius: pos.coords.accuracy, weight: 1, color: mapColor('blue'), fillOpacity: .08 }).addTo(map);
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
function poll(url, onData, ms, base = null) {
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
