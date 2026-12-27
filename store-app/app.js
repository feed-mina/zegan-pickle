// Zegan 스토어판 화면. 구간과 자주 쓰는 곳은 localStorage(내 미니앱의 저장 칸)에만 둔다. 바깥 인터넷은 쓰지 않고, api/ 네 곳만 부른다.
(() => {
  'use strict';
  const $ = (id) => document.getElementById(id);
  const el = (tag, cls, txt) => { const e = document.createElement(tag); if (cls) e.className = cls; if (txt != null) e.textContent = txt; return e; };
  const button = (cls, txt, fn) => { const b = el('button', cls, txt); b.type = 'button'; b.onclick = fn; return b; };

  // ── 저장: 하나에 열쇠 하나. 미니앱의 localStorage 는 초대한 사람과 같이 쓰는 칸이라, 이름 앞에 사람 표시를 붙여 내 것만 읽는다.
  // 누구인지 모르면(보기 전용 링크 등) localStorage 를 쓰지 않고 sessionStorage 에만 둔다. 저장이 막힌 곳에서도 화면은 그대로 돈다.
  const mem = {};
  let box = null, root = 'zegan.';
  const pick1 = (name) => { try { return window[name]; } catch { return null; } };
  const put = (k, v) => { mem[k] = v; try { box.setItem(root + k, JSON.stringify(v)); } catch {} };
  const drop = (k) => { delete mem[k]; try { box.removeItem(root + k); } catch {} };
  const list = (kind) => Object.keys(mem).filter((k) => k.startsWith(kind + '.')).map((k) => mem[k]).sort((a, b) => b.id - a.id);
  const keysIn = (b) => { const out = []; try { for (let i = 0; i < b.length; i++) out.push(b.key(i)); } catch {} return out; };
  async function openBox() {
    let me = '';
    try { me = (await api('me')).me; } catch {}
    box = pick1(me ? 'localStorage' : 'sessionStorage'); root = 'zegan.' + (me || 'guest') + '.';
    for (const k of keysIn(box)) if (k.startsWith(root)) { try { mem[k.slice(root.length)] = JSON.parse(box.getItem(k)); } catch {} }
    for (const k of keysIn(pick1('localStorage'))) if (/^zegan\.(trip|place|names|current)(\.|$)/.test(k)) { try { localStorage.removeItem(k); } catch {} }      // 사람을 나누기 전에 쓰던 칸은 비운다
    $('keepNote').textContent = me ? '구간과 자주 쓰는 곳은 내 화면에만 보여요.' : '지금은 누구인지 확인할 수 없어서, 앱을 닫으면 구간이 지워질 수 있어요.';
  }

  // ── 시각은 모두 한국 시각
  const DAY = 86400000, KST = 9 * 3600000;
  const p2 = (n) => String(n).padStart(2, '0');
  const kst = (ms) => new Date(ms + KST);
  const hm = (ms) => p2(kst(ms).getUTCHours()) + ':' + p2(kst(ms).getUTCMinutes());
  const at = (s) => Date.parse(String(s).replace(' ', 'T') + ':00+09:00');       // '2026-12-23 14:42' → ms
  const nextTime = (hhmm, from, back) => { const [h, m] = hhmm.split(':').map(Number); let t = Math.floor((from + KST) / DAY) * DAY - KST + (h * 60 + m) * 60000; if (t < from - back) t += DAY; return t; };

  async function api(path) {
    let res;
    try { res = await fetch('api/' + path, { cache: 'no-store' }); } catch { throw new Error('offline'); }
    const out = await res.json().catch(() => null);
    if (!res.ok || !out) throw new Error('offline');
    if (out.error) throw new Error(out.reason || out.error);
    return out;
  }

  // ── 화면 바꾸기
  function go(v) {
    for (const k of ['now', 'trip', 'alert']) $('v-' + k).hidden = k !== v;
    document.querySelectorAll('.tabs button').forEach((b) => (b.dataset.go === v ? b.setAttribute('aria-current', 'page') : b.removeAttribute('aria-current')));
    if (v === 'alert') renderAlert();
    if (v === 'trip') renderTrips();
    window.scrollTo(0, 0);
  }
  document.querySelectorAll('[data-go]').forEach((b) => { b.onclick = () => go(b.dataset.go); });
  (function clock() { const d = new Date(), k = kst(d.getTime()); $('clock').textContent = hm(d.getTime()) + ':' + p2(k.getUTCSeconds()); setTimeout(clock, 1000 - d.getMilliseconds() + 5); })();

  // ── 길 모양
  const SPARE = 5;                    // 도착 시각을 정했을 때 빼 두는 여유(분)
  const COLOR = { '1호선': '#0052a4', '2호선': '#00a84d', '3호선': '#ef7c1c', '4호선': '#00a5de', '5호선': '#996cac', '6호선': '#cd7c2f', '7호선': '#747f00', '8호선': '#e6186c', '9호선': '#bdb092', '수인분당선': '#f5a200', '신분당선': '#d4003b', '경의중앙선': '#77c4a3', '공항철도': '#0090d2' };
  const rides = (r) => r.legs.filter((l) => l.kind !== 'W');
  const sig = (r) => rides(r).map((l) => l.line).join('>');
  const rideName = (l) => (l.kind === 'B' ? l.line + (/\d$/.test(l.line) ? '번' : '') : l.line || '전철');
  const ic = (kind, txt, tag = 'span') => el(tag, 'ic ic-' + (kind === 'B' ? 'bus' : kind === 'T' ? 'metro' : kind), txt);
  const foot = (min) => { const e = el('span', 'ft', min + '분'); e.setAttribute('aria-label', '걷기 ' + min + '분'); return e; };
  const legsLine = (r) => { const p = el('p', 'legs'); r.legs.forEach((l, i) => { if (i) p.append(el('i', '', '→')); p.append(l.kind === 'W' ? foot(l.min) : ic(l.kind, rideName(l))); }); return p; };

  // ── 지금 보는 구간: 길은 3분마다, 도착 정보는 40초마다 다시 묻는다
  let routes = [], rows = null, rowsWhy = '', routesAt = 0, rowsAt = 0, loading = false, problem = '', pick = 0, turn = 0;
  const trip = () => mem['trip.' + mem.current] || list('trip')[0] || null;
  const best = () => { const t = trip(), i = routes.findIndex((r) => t && sig(r) === t.sig); return i < 0 ? 0 : i; };
  const firstRide = (r) => rides(r)[0];
  const FAIL = { timeout: '지도 조회가 늦어지고 있어요. 잠시 뒤 다시 해 주세요.', offline: '연결이 끊겼어요. 잠시 뒤 다시 해 주세요.' };

  async function loadRoutes() {
    const t = trip(); if (!t || loading) return;
    const mine = ++turn; loading = true; problem = ''; renderNow();
    try {
      const { routes: got, names: more } = await api('route?from=' + t.from.lat + ',' + t.from.lon + '&to=' + t.to.lat + ',' + t.to.lon);
      for (const n in more || {}) names['b:' + n] = more[n];
      if (mine === turn) { routes = got; routesAt = Date.now(); rows = null; rowsAt = 0; if (!got.length) problem = '갈 수 있는 대중교통 길을 찾지 못했어요.'; }
    } catch (e) { if (mine === turn) problem = FAIL[e.message] || '길을 불러오지 못했어요. 잠시 뒤 다시 해 주세요.'; }
    if (mine !== turn) return;
    loading = false; renderNow(); hangul(); loadRows();
  }
  // 길찾기가 영어로 준 역·정류장 이름을 한글로. 한 번 찾은 이름은 저장해 둔다(버스 정류장은 앞에 b: 를 붙인다).
  let names = {};
  const missed = new Set();                       // 찾아 봤지만 한글 이름을 확신할 수 없는 정류장. 영어로 둔다
  const latin = (n) => /[A-Za-z]/.test(n) && !/[가-힣]/.test(n);
  const stop = (l, side) => { const n = l[side]; return l.kind !== 'T' ? names['b:' + n] || n : (names[n] || n.replace(/역$/, '')) + (/[가-힣]$/.test(names[n] || n) ? '역' : ''); };
  // '지금 위치'로 만든 구간은 길을 찾은 뒤 처음 타는 곳 이름으로 바꿔 적는다. 나중에 다른 곳에서 열어도 출발한 곳이 보이게.
  const HERE = '지금 위치';
  function nameStart() {
    const t = trip(), r = routes[best()]; if (!t || !r) return;
    const l = firstRide(r), n = stop(l, 'from'); if (t.from.name !== HERE && t.from.name !== l.from + ' 근처') return;
    if (!n || t.from.name === n + ' 근처' || (l.kind === 'T' ? !/역$/.test(n) : latin(n) && !missed.has(n))) return;      // 아직 한글 이름을 모른다
    t.from.name = n + ' 근처'; put('trip.' + t.id, t); renderNow(); renderTrips();
  }
  async function hangul() {
    const want = [...new Set(routes.flatMap((r) => rides(r).filter((l) => l.kind === 'T').flatMap((l) => [l.from, l.to])))].filter((n) => /[A-Za-z]/.test(n) && !names[n]).slice(0, 8);
    for (const n of want) { try { const got = (await api('station?name=' + encodeURIComponent(n))).name; if (got) names[n] = got; } catch {} }
    if (want.length) { put('names', names); renderNow(); loadRows(); }
    await hangulStops(); nameStart();
  }
  // 버스 정류장. 보고 있는 길부터 찾는다. 처음 타는 곳은 출발지, 마지막에 내리는 곳은 도착지에서 걸어갈 거리 안이어야 믿는다.
  async function hangulStops() {
    const t = trip(), mine = turn, dist = (a, b) => Math.hypot((a.lat - b.lat) * 111000, (a.lon - b.lon) * 88000), ask = new Map(); if (!t) return;
    const far = Math.round(dist(t.from, t.to) * 0.75 + 3000), mid = { lat: (t.from.lat + t.to.lat) / 2, lon: (t.from.lon + t.to.lon) / 2 };
    for (const r of [routes[best()], ...routes]) {
      if (!r) continue;
      const on = r.legs.findIndex((l) => l.kind !== 'W'), off = r.legs.length - 1 - [...r.legs].reverse().findIndex((l) => l.kind !== 'W'), walk = (list) => list.reduce((n, l) => n + l.min, 0) * 100 + 400;
      r.legs.forEach((l, i) => {
        if (l.kind !== 'B') return;
        for (const [n, near, within] of [[l.from, i === on ? t.from : mid, i === on ? walk(r.legs.slice(0, on)) : far], [l.to, i === off ? t.to : mid, i === off ? walk(r.legs.slice(off + 1)) : far]])
          if (latin(n) && !names['b:' + n] && !missed.has(n) && !ask.has(n)) ask.set(n, [near, within]);
      });
    }
    for (const [n, [near, within]] of [...ask].slice(0, 10)) {
      if (mine !== turn) return;                  // 그사이 다른 구간을 열었다
      try {
        const got = (await api('stop?name=' + encodeURIComponent(n) + '&near=' + near.lat.toFixed(6) + ',' + near.lon.toFixed(6) + '&within=' + within)).name;
        if (got) { names['b:' + n] = got; put('names', names); if (mine === turn) renderNow(); } else missed.add(n);
      } catch {}
    }
  }
  async function loadRows() {
    const r = routes[best()]; if (!r) return;
    const l = firstRide(r), name = l.kind === 'T' ? stop(l, 'from') : l.from, mine = turn;
    if (l.kind === 'T' && !/역$/.test(name)) return;          // 아직 한글 이름을 모른다
    try { rows = (await api('arrivals?mode=' + (l.kind === 'T' ? 'subway' : 'bus') + '&at=' + encodeURIComponent(name))).rows; rowsWhy = ''; }
    catch { if (mine === turn) { rows = null; rowsWhy = 'none'; } }
    if (mine === turn) { rowsAt = Date.now(); renderNow(); }
  }
  // 이 길에서 타는 차만. 전철은 같은 노선에서 종점이 같은 열차와 같은 방향(상행·하행)인 것.
  function mineRows(l) {
    if (!rows) return [];
    const same = rows.filter((x) => (l.kind === 'T' ? x.line.replace(/선$/, '') === l.line.replace(/선$/, '') : x.line === l.line));
    if (l.kind === 'B') return order(same);
    const goal = l.way.replace(/역$/, ''), dirs = new Set(same.filter((x) => goal && x.way.startsWith(goal)).map((x) => x.dir));
    return order(dirs.size ? same.filter((x) => dirs.has(x.dir)) : same);
  }
  const wait = (x) => (x.sec != null ? Math.max(0, x.sec - (Date.now() - rowsAt) / 1000) : (x.away || 0) * 120);
  const order = (a) => a.slice().sort((x, y) => wait(x) - wait(y));
  const unit = (l) => (l.kind === 'B' ? '정류장' : '역');
  const whenText = (x, l) => (x.away === 0 || (x.sec != null && wait(x) < 30) ? '곧 도착' : x.sec != null ? Math.ceil(wait(x) / 60) + '분 후' : x.away + unit(l) + ' 전');
  const trainName = (x, l) => (l.kind === 'B' ? rideName(l) : x.way + '행');

  function planText(t, r) {
    if (t.mode !== 'arrive') return { text: '지금 나가면 ' + hm(at(r.arrive)) + ' 도착 예상', late: false };
    const goal = nextTime(t.target, Date.now(), 30 * 60000), leave = goal - (r.total + SPARE) * 60000, left = Math.round((leave - Date.now()) / 60000);
    return { leave, text: t.target + ' 도착 · 늦어도 ' + hm(leave) + ' 출발' + (left < 0 ? ' (이미 지났어요)' : left <= 60 ? ' · ' + left + '분 남음' : ''), late: left < 0 };
  }
  function renderNow() {
    const t = trip(), r = t && routes[best()];
    $('nowEmpty').hidden = !!t; $('nowBody').hidden = !t; if (!t) return;
    $('nowEyebrow').textContent = t.from.name + ' → ' + t.to.name;
    $('nowMsg').textContent = problem; $('retry').hidden = !problem;
    for (const id of ['nowCard', 'nowPlan', 'nowRoute', 'otherBox', 'nowAlert']) $(id).hidden = !r;
    if (!r) { $('nowTitle').textContent = loading ? '길을 찾는 중…' : '아직 길이 없어요'; $('nextBox').hidden = true; return; }
    const l = firstRide(r), mine = mineRows(l), first = mine[0], plan = planText(t, r);
    $('nowTitle').textContent = first ? trainName(first, l) + ', ' + whenText(first, l) : rideName(l) + ', ' + l.dep + ' 출발';
    $('nowPlan').textContent = plan.text; $('nowPlan').classList.toggle('warn', plan.late);
    $('cardKind').className = 'ic ic-' + (l.kind === 'B' ? 'bus' : 'metro'); $('cardKind').textContent = (l.kind === 'B' ? '버스' : '전철') + ' · ' + stop(l, 'from');
    $('cardName').textContent = rideName(l) + (l.way ? ' · ' + l.way + ' 방면' : '');
    $('cardWhen').textContent = first ? whenText(first, l) : l.dep;
    $('cardChips').replaceChildren(el('span', 'chip new', first ? '실시간 · ' + hm(rowsAt) + ' 기준' : '시간표 기준'), ...(first && first.sec == null && first.away > 0 ? [el('span', 'chip', '약 ' + first.away * 2 + '분 어림')] : []), ...(first ? [el('span', 'chip', '시간표 ' + l.dep)] : []));
    $('cardNote').hidden = !!first || !rowsWhy; $('cardNote').textContent = l.kind === 'B' ? '이 정류장은 실시간 위치를 받지 못해 시간표로 보여 드려요. 실제와 몇 분 다를 수 있어요.' : '실시간 정보를 받지 못해 시간표로 보여 드려요.';
    $('nowCard').onclick = () => openRoute(best());
    $('nowRoute').replaceChildren(legsLine(r), el('span', 'more', '약 ' + r.total + '분 · 갈아타기 ' + (rides(r).length - 1) + '번 · 자세히 ›')); $('nowRoute').onclick = () => openRoute(best());
    $('nextBox').hidden = mine.length < 2;
    $('nextRows').replaceChildren(...mine.slice(1, 4).map((x) => { const li = el('li'), b = button('', null, () => openRoute(best())), d = el('div'); d.append(ic(l.kind, trainName(x, l), 'b')); b.append(d, el('span', 'n', whenText(x, l))); li.append(b); return li; }));
    const other = routes.map((x, i) => [x, i]).filter(([, i]) => i !== best()); $('otherBox').hidden = !other.length;
    $('otherRows').replaceChildren(...other.map(([x, i]) => { const li = el('li'), b = button('', null, () => openRoute(i)), d = el('div'); d.append(legsLine(x), el('small', '', x.leave.slice(11) + ' 출발 → ' + x.arrive.slice(11) + ' 도착')); b.append(d, el('span', 'n', x.total + '분')); li.append(b); return li; }));
    if (!$('sheet').hidden) renderSheet();
  }
  $('retry').onclick = $('refresh').onclick = () => { routesAt = 0; loadRoutes(); };
  setInterval(() => { if (document.hidden || !trip() || $('v-now').hidden || loading) return; if (Date.now() - routesAt > 180000) loadRoutes(); else if (Date.now() - rowsAt > 40000) loadRows(); else renderNow(); }, 10000);
  document.addEventListener('visibilitychange', () => { if (!document.hidden && trip() && Date.now() - routesAt > 60000) loadRoutes(); });

  // ── 자세히 보기
  let opener = null;
  function openRoute(i) { pick = i; opener = document.activeElement; renderSheet(); const s = $('sheet'); s.hidden = false; $('sheetBody').scrollTop = 0; requestAnimationFrame(() => requestAnimationFrame(() => s.classList.add('open'))); $('sheetClose').focus(); }
  function closeSheet() { const s = $('sheet'); if (s.hidden) return; s.classList.remove('open'); setTimeout(() => { s.hidden = true; if (opener) opener.focus(); }, 240); }
  $('sheetClose').onclick = $('dim').onclick = closeSheet;
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeSheet(); });
  function renderSheet() {
    const r = routes[pick], t = trip(); if (!r) return;
    $('sheetFrom').textContent = t.from.name + ' → ' + t.to.name;
    const sum = el('div', 'rsum'), right = el('span', '', '도착 예상'), ol = el('ol', 'rtl'), bar = el('div', 'rbar'); bar.setAttribute('aria-hidden', 'true');
    right.append(el('strong', '', r.arrive.slice(11))); sum.append(el('b', '', '약 ' + r.total + '분'), right);
    const color = (l) => (l.kind === 'B' ? '#dc2626' : COLOR[l.line] || '#2563eb');
    const row = (cls, time, box, c) => { const li = el('li', cls); if (c) li.style.setProperty('--c', c); const rail = el('span', 'rail'); if (cls.includes('pt')) rail.append(el('span', 'dot')); li.append(el('em', '', time), rail, box); ol.append(li); };
    const name = (txt, sub) => { const d = el('div', 'nm', txt); if (sub) d.append(el('small', '', sub)); return d; };
    row('pt start', r.leave.slice(11), name('출발', t.from.name));
    for (const l of r.legs) {
      const seg = el('i', l.kind === 'W' ? 'w' : ''); seg.style.flex = String(Math.max(l.min, 2)); if (l.kind !== 'W') seg.style.setProperty('--c', color(l)); bar.append(seg);
      if (l.kind === 'W') { const d = el('div', 'walkrow'); d.append(foot(l.min), document.createTextNode(' 걷기')); row('w', '', d); continue; }
      const c = color(l), box = el('div', 'ride'), h = el('div', 'h'), lane = el('span', 'lane', rideName(l)); h.append(lane, el('small', '', l.way ? l.way + ' 방면' : '')); box.append(h, el('p', 'rnote', (l.stops ? l.stops + '개 ' + unit(l) + ' · ' : '') + l.min + '분'));
      row('pt', l.dep, name(stop(l, 'from'), '여기서 ' + (l.kind === 'B' ? '버스' : '전철') + ' 타요'), c); row('', '', box, c); row('pt', l.arr, name(stop(l, 'to'), '여기서 내려요'), c);
    }
    row('pt end', r.arrive.slice(11), name('도착', t.to.name));
    const use = button('btn', '이 길로 보기 →', () => { t.sig = sig(r); put('trip.' + t.id, t); rows = null; rowsWhy = ''; closeSheet(); renderNow(); loadRows(); });
    $('sheetBody').replaceChildren(sum, bar, ol, el('p', 'rnote', '시각은 시간표 기준이라 실제와 조금 다를 수 있어요.'), ...(pick === best() ? [] : [use]));
  }

  // ── 구간 만들기
  let draft = {}, editing = false;
  const PART = { from: { title: '어디서 출발하세요?', btn: '여기서 출발해요 →' }, to: { title: '어디로 가세요?', btn: '여기로 가요 →' } };
  let part = 'from';
  function step(n) {
    $('tripList').hidden = !!n; $('setup').hidden = !n; $('st-place').hidden = n !== 'from' && n !== 'to'; $('st-save').hidden = n !== 'save'; $('setupMsg').textContent = '';
    if (n === 'from' || n === 'to') { part = n; editing = false; $('placeStep').textContent = n === 'from' ? '출발 · 1 / 3' : '도착 · 2 / 3'; $('placeTitle').textContent = PART[n].title; $('q').value = ''; $('found').replaceChildren(); $('here').hidden = n !== 'from'; renderPlaces(); }
    if (n === 'save') { $('saveText').textContent = draft.from.name + ' → ' + draft.to.name; $('tripName').value = draft.name || ''; mode(draft.mode || 'now'); if (draft.target) $('target').value = draft.target; }
    if (!n) renderTrips();
    window.scrollTo(0, 0);
  }
  const choose = (p) => { draft[part] = { name: p.label || p.name, lat: p.lat, lon: p.lon }; step(part === 'from' ? 'to' : 'save'); };
  function renderPlaces() {
    const all = list('place'), box = $('places'); box.hidden = !all.length; if (!all.length) return;
    const head = el('div', 'phead'), r = el('div', 'places' + (editing ? ' edit' : ''));
    head.append(el('span', 'lbl', editing ? '누르면 지워져요' : '자주 쓰는 곳'), button('go mute', editing ? '다 했어요' : '고치기', () => { editing = !editing; renderPlaces(); }));
    r.append(...all.map((p) => button('chipbtn', p.label, () => { if (editing) { drop('place.' + p.id); renderPlaces(); } else choose(p); }))); box.replaceChildren(head, r);
  }
  const short = (s) => { const w = s.split(' '); return w.length > 2 && /(시|군|구|도)$/.test(w[1]) ? w.slice(-2).join(' ') : s; };
  async function find() {
    const q = $('q').value.trim(), b = $('find'); if (q.length < 2) { $('setupMsg').textContent = '두 글자 넘게 적어 주세요.'; return; }
    b.disabled = true; b.textContent = '찾는 중…'; $('setupMsg').textContent = ''; $('found').replaceChildren();
    try {
      const got = (await api('place?q=' + encodeURIComponent(q))).places;
      if (!got.length) $('setupMsg').textContent = '찾지 못했어요. 역 이름이나 도로명 주소로 다시 적어 주세요.';
      $('found').replaceChildren(...got.map((p) => {
        const c = el('div', 'found'), keep = el('div', 'keep'), pr = el('div', 'picks'); c.append(el('b', '', p.name), el('p', 'desc', p.address === p.name ? '' : p.address), button('btn', PART[part].btn, () => choose({ ...p, name: short(p.name) })));
        pr.append(...['집', '회사', short(p.name).slice(0, 10)].map((label) => button('chipbtn', label, () => {
          const old = list('place').find((x) => x.label === label), id = old ? old.id : Date.now(); if (!old && list('place').length >= 8) { $('setupMsg').textContent = '자주 쓰는 곳은 8개까지예요.'; return; }
          put('place.' + id, { id, label, lat: p.lat, lon: p.lon }); $('setupMsg').textContent = "'" + label + "' 버튼으로 저장했어요."; renderPlaces();
        }))); keep.append(el('span', 'lbl', '자주 쓰는 곳으로 저장'), pr); c.append(keep); return c;
      }));
    } catch (e) { $('setupMsg').textContent = FAIL[e.message] || '찾지 못했어요. 다시 해 주세요.'; }
    b.disabled = false; b.textContent = '찾기';
  }
  $('find').onclick = find; $('q').onkeydown = (e) => { if (e.key === 'Enter' && !e.isComposing) { e.preventDefault(); find(); } };
  $('here').onclick = () => {
    const no = (e) => { $('setupMsg').textContent = (e && e.code === 1 ? '위치 권한이 꺼져 있어요.' : '지금 위치를 받지 못했어요.') + ' 위 칸에 주소나 역 이름을 적어 주세요.'; };
    if (!navigator.geolocation) return no();
    $('setupMsg').textContent = '위치를 확인하는 중…'; const timer = setTimeout(no, 15000);
    navigator.geolocation.getCurrentPosition((p) => { clearTimeout(timer); if (part === 'from' && !$('st-place').hidden) choose({ name: HERE, lat: +p.coords.latitude.toFixed(6), lon: +p.coords.longitude.toFixed(6) }); }, (e) => { clearTimeout(timer); no(e); }, { timeout: 12000, maximumAge: 60000 });
  };
  function mode(m) { draft.mode = m; for (const b of $('mode').children) b.setAttribute('aria-pressed', String(b.dataset.mode === m)); $('targetBox').hidden = m !== 'arrive'; }
  $('mode').onclick = (e) => { const b = e.target.closest('button'); if (b) mode(b.dataset.mode); };
  const begin = () => { draft = {}; step('from'); };
  $('start').onclick = () => { go('trip'); begin(); }; $('add').onclick = begin; $('setupClose').onclick = () => step(0); $('back').onclick = () => (part === 'to' ? step('from') : step(0)); $('saveBack').onclick = () => step('to');
  $('save').onclick = () => {
    const id = draft.id || Date.now(); if (draft.mode === 'arrive' && !$('target').value) { $('setupMsg').textContent = '도착하고 싶은 시각을 넣어 주세요.'; return; }
    if (!draft.id && list('trip').length >= 8) { $('setupMsg').textContent = '구간은 8개까지예요. 하나를 지우고 다시 해 주세요.'; return; }
    const t = { id, name: $('tripName').value.trim().slice(0, 12), from: draft.from, to: draft.to, mode: draft.mode, target: draft.mode === 'arrive' ? $('target').value : '', sig: draft.sig || '' };
    put('trip.' + id, t); step(0); view(id);
  };
  function view(id) { put('current', id); turn++; loading = false; routes = []; rows = null; rowsWhy = ''; routesAt = 0; go('now'); loadRoutes(); }
  function renderTrips() {
    const all = list('trip'), cur = trip(); $('tripCount').textContent = '저장한 구간 ' + all.length + '개';
    $('trips').replaceChildren(...all.map((t) => {
      const on = cur && cur.id === t.id, c = el('div', 'trip' + (on ? ' on' : '')), d = el('div'), a = el('div', 'acts');
      d.append(el('span', 'kind', (t.name || '구간') + (t.target ? ' · ' + t.target + ' 도착' : '')), el('b', '', t.from.name + ' → ' + t.to.name));
      a.append(on ? el('span', 'pill-on', '보는 중') : button('pick', '보기 →', () => view(t.id)), button('pick', '고치기', () => { draft = JSON.parse(JSON.stringify(t)); step('save'); }), button('pick', '지우기', () => { drop('trip.' + t.id); if (on) { turn++; loading = false; routes = []; rows = null; renderNow(); if (trip()) loadRoutes(); } renderTrips(); }));
      c.append(d, a); return c;
    }));
    if (!all.length) $('trips').append(el('p', 'desc', '아직 저장한 구간이 없어요.'));
  }

  // ── 알림: 나가기 10분 전쯤 알려 달라고 피클에게 부탁한다.
  // 피클에게 말을 거는 링크는 HTML 에 미리 적힌 것만, 한 페이지에 100개까지 열린다.
  // 그래서 가까운 것은 「몇 분 뒤」(6시간까지), 평일 반복은 20분 단위 시각(05:00~21:40)으로 적어 두고 맞는 것만 보여 준다.
  const linkIds = (letter) => [...document.querySelectorAll('#asks a')].map((a) => a.id).filter((id) => id.startsWith(letter));
  const SOON = linkIds('in').map((id) => Number(id.slice(2))), WEEK = linkIds('w');
  const ask = (id, txt, cls) => { const a = $(id); a.className = cls; a.textContent = txt; a.hidden = false; };
  function renderAlert() {
    const t = trip(), r = t && routes[best()], now = Date.now(); document.querySelectorAll('#asks a').forEach((a) => { a.hidden = true; });
    if (!r) { $('alertTitle').textContent = t ? '길을 먼저 불러와 주세요' : '구간을 먼저 만들어 주세요'; $('alertSub').textContent = t ? "'지금'을 한 번 열면 돼요." : "'구간'에서 만들 수 있어요."; $('alertNote').textContent = ''; return; }
    const leave = t.mode === 'arrive' ? planText(t, r).leave : at(r.leave), left = Math.floor((leave - now) / 60000), day = (ms) => Math.floor((ms + KST) / DAY);
    $('alertTitle').textContent = (day(leave) > day(now) ? '내일 ' : '') + hm(leave) + '에 나가야 해요'; $('alertSub').textContent = t.from.name + ' → ' + t.to.name + (t.target ? ' · ' + t.target + ' 도착' : '');
    const min = SOON.filter((m) => m <= Math.max(left - 10, left >= 8 ? 5 : 0)).pop();
    if (!min) $('alertNote').textContent = left < 0 ? '나갈 시각이 이미 지났어요.' : '나갈 때가 가까워서 알림은 맞출 수 없어요.';
    else if (left - 10 > SOON[SOON.length - 1] + 10) $('alertNote').textContent = '한 번만 받는 알림은 나가기 6시간 전부터 맞출 수 있어요.';
    else { ask('in' + min, hm(now + min * 60000) + '에 한 번 알림 받기 →', 'btn'); $('alertNote').textContent = '누른 뒤 채팅에서 예약됐는지 확인해 주세요.'; }
    if (t.mode !== 'arrive') return;
    const w = 'w' + hm(Math.floor((leave - 10 * 60000) / 1200000) * 1200000).replace(':', '');
    if (WEEK.includes(w)) ask(w, '평일마다 ' + w.slice(1, 3) + ':' + w.slice(3) + '에 알림 받기 →', 'btn ghost');
  }
  setInterval(() => { if (!document.hidden && !$('v-alert').hidden) renderAlert(); }, 20000);

  // ── 내 기록 모두 지우기: 두 번 눌러야 지워진다
  let armed = 0;
  $('wipe').onclick = () => {
    if (Date.now() - armed > 6000) { armed = Date.now(); $('wipe').textContent = '한 번 더 누르면 모두 지워져요'; setTimeout(() => { $('wipe').textContent = '내 기록 모두 지우기'; }, 6000); return; }
    armed = 0; Object.keys(mem).forEach(drop); names = {}; turn++; loading = false; routes = []; rows = null; $('wipe').textContent = '모두 지웠어요'; renderNow(); renderTrips();
  };

  openBox().then(() => { names = mem.names || {}; $('nowWait').hidden = true; renderNow(); renderTrips(); if (trip()) loadRoutes(); });
})();
