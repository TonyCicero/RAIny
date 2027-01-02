/*
  Bottom navigation and the place picker, used by every page.
  A place is { name, detail, lat, lon }. The current and saved places live in this browser's localStorage.
*/
const App = (() => {
  // Keep in step with CITIES in scripts/forecast.py: the home page uses these coordinates to find a city's own forecast
  const CITIES = Object.entries({
    'Washington': [38.9, -77.04], 'Philadelphia': [39.95, -75.16], 'Richmond': [37.54, -77.44],
    'Pittsburgh': [40.44, -79.99], 'Roanoke': [37.27, -79.94], 'Atlantic City': [39.37, -74.45],
    'Norfolk': [36.85, -76.29], 'Scranton': [41.41, -75.66], 'Davis WV': [39.13, -79.47],
    'Baltimore': [39.29, -76.61], 'Harrisburg': [40.27, -76.88], 'Allentown': [40.6, -75.49],
    'State College': [40.79, -77.86], 'Erie': [42.13, -80.09], 'New York': [40.71, -74.01],
    'Trenton': [40.22, -74.76], 'Dover': [39.16, -75.52], 'Ocean City': [38.34, -75.08],
    'Hagerstown': [39.64, -77.72], 'Winchester': [39.18, -78.16], 'Charlottesville': [38.03, -78.48],
    'Lynchburg': [37.41, -79.14], 'Charleston WV': [38.35, -81.63], 'Morgantown': [39.63, -79.96],
    'Bristol': [36.6, -82.19]
  }).map(([name, [lat, lon]]) => ({ name, detail: '', lat, lon }));

  const AREA = { west: -83, south: 36.4, east: -73.2, north: 42.6 };
  const inArea = (lat, lon) => lat > AREA.south && lat < AREA.north && lon > AREA.west && lon < AREA.east;
  const OUTSIDE = 'That is outside the area RAIny covers (the Mid-Atlantic).';

  // The mobile app carries its own copy of the pages but reads forecasts from the live site, so they are never stale
  const LIVE = 'https://tonycicero.github.io/RAIny/';
  const data = file => (window.Capacitor?.isNativePlatform?.() ? LIVE : '') + file;

  const esc = s => String(s ?? '').replace(/[&<>"']/g, m => `&#${m.charCodeAt(0)};`);
  const svg = d => `<svg class="ic" viewBox="0 0 24 24" aria-hidden="true">${d}</svg>`;
  const ICON = {
    home: svg('<path d="M4 11l8-7 8 7v9h-5v-6H9v6H4z"/>'),
    radar: svg('<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="4.5"/><path d="M12 12l6.4-6.4"/>'),
    accuracy: svg('<path d="M4 20h16M7 16v-5M12 16V5M17 16V9"/>'),
    pin: svg('<path d="M12 21s7-6.2 7-11.5A7 7 0 0 0 5 9.500C5 14.800 12 21 12 21z"/><circle cx="12" cy="9.500" r="2.500"/>'),
    down: svg('<path d="M6 9l6 6 6-6"/>'),
    star: svg('<path d="M12 4l2.500 5.200 5.700.800-4.100 4 1 5.700-5.100-2.700-5.100 2.700 1-5.700-4.100-4 5.700-.800z"/>'),
    edit: svg('<path d="M5 19l1-4L16 5l3 3L9 18z"/>'),
    close: svg('<path d="M6 6l12 12M18 6L6 18"/>')
  };

  // ---- Places ----

  // The Android app's home screen widgets show the same place (mobile/android/.../WidgetsPlugin.java)
  function tellWidgets() {
    const cap = window.Capacitor;
    if (!cap?.isNativePlatform?.() || !cap.nativePromise) return;
    const { name, lat, lon } = current;
    cap.nativePromise('Widgets', 'setPlace', { name, lat, lon }).catch(() => {}); // an app version without widgets
  }

  const key = p => `${(+p.lat).toFixed(4)},${(+p.lon).toFixed(4)}`;
  const tidy = p => ({ name: String(p.name), detail: String(p.detail || ''), lat: +p.lat, lon: +p.lon });
  const valid = p => p && p.name && inArea(+p.lat, +p.lon);

  function read(name, fallback) {
    try {
      return JSON.parse(localStorage.getItem(name)) ?? fallback;
    } catch {
      return fallback;
    }
  }

  function write(name, value) {
    try {
      localStorage.setItem(name, JSON.stringify(value));
    } catch {
      // storage is blocked or full: the choice lasts until the page closes
    }
  }

  let saved, current;
  const listeners = [];

  function load() {
    const list = read('rainy.saved', []);
    saved = (Array.isArray(list) ? list : []).filter(valid).map(tidy);
    const last = read('rainy.place', null);
    current = valid(last) ? tidy(last) : saved[0] || CITIES[0];
  }
  load();
  tellWidgets();

  const savedAs = p => saved.find(s => key(s) == key(p));

  function store() {
    write('rainy.saved', saved);
    refresh();
  }

  function setPlace(p) {
    current = tidy(savedAs(p) || p);
    write('rainy.place', current);
    tellWidgets();
    refresh();
    listeners.forEach(f => f(current));
  }

  function toggleSaved(p) {
    saved = savedAs(p) ? saved.filter(s => key(s) != key(p)) : [...saved, tidy(p)];
    store();
  }

  function rename(p, name) {
    const entry = savedAs(p);
    if (!entry || !name.trim()) return;
    entry.name = name.trim().slice(0, 40);
    if (key(current) == key(p)) {
      current = tidy(entry);
      write('rainy.place', current);
      tellWidgets();
    }
    store();
  }

  // ---- Search ----

  // Photon searches OpenStreetMap. Only places inside the forecast area are returned.
  async function search(text, signal) {
    const url = new URL('https://photon.komoot.io/api/');
    url.search = new URLSearchParams({
      q: text, limit: 8, lang: 'en', bbox: [AREA.west, AREA.south, AREA.east, AREA.north].join(',')
    });
    const r = await fetch(url, { signal });
    if (!r.ok) throw Error(r.status);

    const zip = /^\d{5}$/.test(text) ? text : null;
    const seen = new Set();
    const out = [];
    for (const f of (await r.json()).features) {
      const q = f.properties;
      const [lon, lat] = f.geometry.coordinates;
      if (q.countrycode != 'US' || !inArea(lat, lon)) continue;
      if (zip && q.name != zip && q.postcode != zip) continue;

      const street = [q.housenumber, q.street].filter(Boolean).join(' ');
      const isZip = zip && q.name == zip;
      const name = isZip ? [q.city || q.county, zip].filter(Boolean).join(' ') : q.name || street;
      const parts = [q.name && street != q.name && street, !isZip && q.city != name && q.city,
        !q.city && q.county && q.county.replace(/( County)?$/, ' County'), q.state];
      const detail = parts.filter(Boolean).join(', ');
      if (!name || seen.has(name + detail)) continue;
      seen.add(name + detail);
      out.push({ name, detail, lat, lon });
    }
    return out;
  }

  // ---- Place bar and picker ----

  let bar, box, results = [], editing = null;

  const starButton = p => {
    const on = !!savedAs(p);
    return `<button type="button" class="star" data-star="${key(p)}" aria-pressed="${on}"
      aria-label="${on ? 'Remove' : 'Save'} ${esc(p.name)}">${ICON.star}</button>`;
  };

  function refresh() {
    if (!bar) return;
    bar.innerHTML = `
      <div class="top">
        <button type="button" class="place" aria-haspopup="dialog" aria-label="Change location, now ${esc(current.name)}">
          ${ICON.pin}<span>${esc(current.name)}</span>${ICON.down}
        </button>
        ${starButton(current)}
      </div>
      <div class="chips">${saved.map(p =>
        `<button type="button" data-go="${key(p)}" aria-pressed="${key(p) == key(current)}">${esc(p.name)}</button>`
      ).join('')}</div>`;
    if (box?.open) lists();
  }

  const row = (p, tools) => `
    <li>
      <button type="button" class="pick" data-go="${key(p)}">
        <span>${esc(p.name)}</span>${p.detail ? `<small>${esc(p.detail)}</small>` : ''}
      </button>
      ${tools}
    </li>`;

  const savedRow = p => editing == key(p)
    ? `<li><input id="rename" aria-label="New name" maxlength="40" value="${esc(p.name)}"></li>`
    : row(p, `
        <button type="button" class="tool" data-edit="${key(p)}" aria-label="Rename ${esc(p.name)}">${ICON.edit}</button>
        <button type="button" class="tool" data-star="${key(p)}" aria-label="Remove ${esc(p.name)}">${ICON.close}</button>`);

  function lists() {
    box.querySelector('.found').innerHTML = results.map(p => row(p, starButton(p))).join('');
    box.querySelector('.rest').innerHTML = `
      ${saved.length ? `<h3>Saved places</h3><ul>${saved.map(savedRow).join('')}</ul>` : ''}
      <h3>Cities</h3><ul>${CITIES.map(p => row(p, starButton(p))).join('')}</ul>`;
    box.querySelector('.rest').hidden = results.length > 0;
  }

  const say = text => {
    box.querySelector('.status').textContent = text;
  };

  function build() {
    box = document.createElement('dialog');
    box.className = 'picker';
    box.setAttribute('aria-label', 'Choose a location');
    box.innerHTML = `
      <header><h2>Choose a location</h2>
        <button type="button" class="tool" data-close aria-label="Close">${ICON.close}</button></header>
      <form><input type="search" aria-label="Address, ZIP code or town" placeholder="Address, ZIP code or town"
        autocomplete="off" enterkeyhint="search"></form>
      <button type="button" data-me>${ICON.pin}Use my location</button>
      <p class="note status" role="status"></p>
      <ul class="found"></ul>
      <div class="rest"></div>
      <p class="note">Tap a star to save a place. Saved places stay on this device. Searches are sent to
        <a href="https://photon.komoot.io" target="_blank" rel="noopener">Photon</a>, using data ©
        <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a>.</p>`;
    document.body.append(box);

    const input = box.querySelector('input');
    let timer, request;

    async function run() {
      clearTimeout(timer);
      request?.abort();
      const text = input.value.trim();
      if (text.length < 3) {
        results = [];
        say('');
        lists();
        return;
      }
      const mine = request = new AbortController();
      say('Searching…');
      try {
        const found = await search(text, mine.signal);
        if (mine.signal.aborted) return;
        results = found;
        say(found.length ? '' : 'Nothing found in the area RAIny covers. Try adding the town or state.');
      } catch (e) {
        if (mine.signal.aborted) return;
        results = [];
        say('Search is unavailable right now. You can still pick a city below.');
      }
      lists();
    }

    input.oninput = () => {
      clearTimeout(timer);
      request?.abort();
      timer = setTimeout(run, 350);
    };
    box.querySelector('form').onsubmit = e => {
      e.preventDefault();
      run();
    };
    box.onclose = () => {
      clearTimeout(timer);
      request?.abort();
      input.value = '';
      results = [];
      editing = null;
      say('');
    };
    box.onclick = e => {
      if (e.target == box) { // the backdrop, unless the click was on the dialog's own padding
        const r = box.getBoundingClientRect();
        if (e.clientY < r.top || e.clientY > r.bottom || e.clientX < r.left || e.clientX > r.right) box.close();
      }
    };
  }

  function locate() {
    if (!navigator.geolocation) return say('This device does not share its location.');
    say('Finding your location…');
    navigator.geolocation.getCurrentPosition(({ coords }) => {
      if (!box.open) return;
      if (!inArea(coords.latitude, coords.longitude)) return say(OUTSIDE);
      box.close();
      setPlace({ name: 'My location', lat: coords.latitude, lon: coords.longitude });
    }, e => say(e.code == 1
      ? 'Location access is turned off for this site. You can search instead.'
      : 'Your location is unavailable right now. You can search instead.'),
    { timeout: 15000, maximumAge: 300000 });
  }

  const find = k => [...saved, ...results, ...CITIES, current].find(p => key(p) == k);

  function finishRename(keep) {
    const input = document.getElementById('rename');
    const p = editing && find(editing);
    editing = null;
    if (keep && p && input) rename(p, input.value);
    lists();
  }

  document.addEventListener('click', e => {
    const b = e.target.closest?.('.placebar button, .picker button');
    if (!b) return;
    const d = b.dataset;
    if (b.classList.contains('place')) {
      if (!box) build();
      lists();
      box.showModal();
      box.scrollTop = 0;
    } else if (d.star) {
      const inBar = bar.contains(b);
      toggleSaved(find(d.star));
      // redrawing replaced the button, so put keyboard focus back
      (inBar ? bar : box).querySelector(`[data-star="${d.star}"]`)?.focus();
    } else if (d.edit) {
      editing = d.edit;
      lists();
      document.getElementById('rename').select();
    } else if (d.go) {
      const p = find(d.go);
      if (box?.open) box.close();
      setPlace(p);
    } else if ('me' in d) {
      locate();
    } else if ('close' in d) {
      box.close();
    }
  });
  document.addEventListener('keydown', e => {
    if (e.target.id != 'rename' || (e.key != 'Enter' && e.key != 'Escape')) return;
    e.preventDefault(); // Escape would also close the picker
    finishRename(e.key == 'Enter');
  });
  document.addEventListener('focusout', e => {
    if (e.target.id == 'rename' && editing) finishRename(true);
  });

  // Coming back with the browser's back button restores the old page: catch up with changes made elsewhere
  addEventListener('pageshow', e => {
    if (!e.persisted) return;
    const before = key(current);
    load();
    refresh();
    if (key(current) != before) listeners.forEach(f => f(current));
  });

  // ---- Navigation ----

  const page = location.pathname.split('/').pop().replace('.html', '') || 'index';
  const nav = document.createElement('nav');
  nav.className = 'nav';
  nav.setAttribute('aria-label', 'Main');
  nav.innerHTML = [['index', 'Home', ICON.home], ['radar', 'Radar', ICON.radar], ['accuracy', 'Accuracy', ICON.accuracy]]
    .map(([file, text, icon]) =>
      `<a href="${file}.html"${file == page ? ' aria-current="page"' : ''}>${icon}${text}</a>`)
    .join('');
  document.body.append(nav);

  return {
    data,
    place: () => current,
    setPlace,
    onPlace: f => listeners.push(f),
    placeBar(el) {
      bar = el;
      bar.classList.add('placebar');
      refresh();
    }
  };
})();
