// Zegan 피클 미니앱 전용 서버. 도착 정보·길찾기·주소 찾기 「보기」만 한다.
// 글을 받거나 저장하는 주소가 없다. 노래·텔레그램·키링 기능도 없다. 바깥 패키지 없이 Node 기본 기능만 쓴다.
// 지키는 것: 열쇠는 .env 에만 · 주소와 좌표는 기록하지 않음 · 조회 횟수는 하루 상한을 넘기지 않음.
import http from 'node:http';
import { pathToFileURL } from 'node:url';
import { clean, stationName, walkMin, normalizeSubway, normalizeGbus, normalizeSbus, normalizeOdsay } from './normalize.mjs';

const KAKAO = 'https://dapi.kakao.com/v2/local/';
const GBUS = 'https://apis.data.go.kr/6410000/';
const SUBWAY = 'http://swopenapi.seoul.go.kr/api/subway/';
const SBUS = 'http://ws.bus.go.kr/api/rest/stationinfo/getStationByUid?';
const ODSAY = 'https://api.odsay.com/v1/api/searchPubTransPathT?';
const KEEP_MS = 25_000;          // 같은 역·정류장은 이 동안 다시 묻지 않고 받아 둔 것을 준다
const PER_MINUTE = 120;          // 한 곳에서 1분에 부를 수 있는 횟수

export const keysOf = (env) => ({ place: env.KAKAO_REST_API_KEY || '', subway: env.REAL_TIME_STATION_ARRIVAL || '', gbus: env.GYEONGGI_ARR_INFO_BY || '', sbus: env.SEOUL_ARR_INFO_BY || '', route: env.ODSAY_API_KEY || '' });
const LIMIT_ENV = { place: 'LIMIT_PLACE', subway: 'LIMIT_SUBWAY', gbus: 'LIMIT_GBUS', sbus: 'LIMIT_SBUS', route: 'LIMIT_ROUTE' };
const fail = (code, detail = '', status = 502) => Object.assign(new Error(code), { code, detail: detail || code, status });

async function getJson(url, headers = {}) {
  let res;
  try { res = await fetch(url, { headers: { Accept: 'application/json', ...headers }, redirect: 'manual', signal: AbortSignal.timeout(8000) }); }
  catch (e) { throw fail('provider_error', e?.name === 'TimeoutError' ? 'timeout' : 'network'); }
  if (res.status === 429) throw fail('quota', 'http_429');
  const text = await res.text().catch(() => '');
  // 공공데이터포털은 열쇠 문제를 XML 로 알려 준다.
  if (/SERVICE_KEY_IS_NOT_REGISTERED|SERVICE KEY IS NOT REGISTERED/i.test(text)) throw fail('provider_error', 'key_not_registered');
  if (/SERVICE ACCESS DENIED|SERVICE_ACCESS_DENIED|NO_OPENAPI_SERVICE/i.test(text)) throw fail('provider_error', 'access_denied');
  if (/LIMITED_NUMBER_OF_SERVICE_REQUESTS_EXCEEDS/i.test(text)) throw fail('quota', 'limit_exceeded');
  if (res.status !== 200) throw fail('provider_error', 'http_' + res.status);
  try { return JSON.parse(text); } catch { throw fail('provider_error', /^\s*</.test(text) ? 'not_json_xml' : 'not_json'); }
}
const inKorea = (lon, lat) => Number.isFinite(lon) && Number.isFinite(lat) && lon >= 124 && lon <= 132 && lat >= 33 && lat <= 39;
const num = (q, k) => (q.get(k) ? Number(q.get(k)) : NaN);

export function createApi(env, now = Date.now) {
  const keys = keysOf(env);
  const limits = Object.fromEntries(Object.entries(LIMIT_ENV).map(([k, name]) => { const n = Number(env[name] || 900); return [k, Number.isFinite(n) && n >= 0 ? n : 900]; }));
  let day = '', used = {};
  const kept = new Map();
  // 열쇠가 있는지, 오늘 쓸 횟수가 남았는지 보고 한 번 센다.
  function spend(kind) {
    if (!keys[kind]) throw fail('no_key', kind, 503);
    const today = new Date(now() + 9 * 3600_000).toISOString().slice(0, 10);
    if (today !== day) { day = today; used = {}; }
    if ((used[kind] || 0) >= limits[kind]) throw fail('quota', 'daily_' + kind, 429);
    used[kind] = (used[kind] || 0) + 1;
    return keys[kind];
  }
  const kakao = (path, params) => { const key = spend('place'); return getJson(KAKAO + path + '?' + new URLSearchParams(params), { Authorization: 'KakaoAK ' + key }); };

  async function geocode(text) {
    let d = (await kakao('search/address.json', { query: text, size: 1 })).documents?.[0];
    if (!d) d = (await kakao('search/keyword.json', { query: text, size: 1 })).documents?.[0];
    if (!d || !inKorea(Number(d.x), Number(d.y))) return null;
    return { name: d.place_name || d.road_address?.address_name || d.address_name || text, lon: Number(d.x), lat: Number(d.y) };
  }
  // 좌표 → 그 자리의 주소 한 줄(도로명이 없으면 지번). 「지금 위치로 시작」한 구간에 붙일 이름이다.
  async function addressAt(lon, lat) {
    const d = (await kakao('geo/coord2address.json', { x: lon, y: lat })).documents?.[0];
    const name = clean(d?.road_address?.address_name || d?.address?.address_name);
    return name ? { name } : null;
  }
  async function nearbySubway(lon, lat) {
    const json = await kakao('search/category.json', { category_group_code: 'SW8', x: lon, y: lat, radius: 1500, sort: 'distance', size: 10 });
    const seen = new Map();
    for (const d of json.documents || []) {
      const station = stationName(d.place_name), line = clean(d.place_name).split(' ').slice(1).join(' ');
      if (!station) continue;
      const cur = seen.get(station);
      if (!cur) seen.set(station, { station, lines: line ? [line] : [], walk: walkMin(Number(d.distance)) });
      else if (line && !cur.lines.includes(line)) cur.lines.push(line);
    }
    return [...seen.values()].slice(0, 5);
  }
  async function nearbyGbus(lon, lat) {
    const json = await getJson(GBUS + 'busstationservice/v2/getBusStationAroundListv2?' + new URLSearchParams({ serviceKey: spend('gbus'), x: lon, y: lat, format: 'json' }));
    const items = json?.response?.msgBody?.busStationAroundList;
    return (Array.isArray(items) ? items : items ? [items] : [])
      .map((s) => ({ id: String(s.stationId ?? ''), name: clean(s.stationName), no: clean(s.mobileNo), dist: Number(s.distance) || 0, walk: walkMin(Number(s.distance)) }))
      .filter((s) => /^\d{1,12}$/.test(s.id) && s.name).sort((a, b) => a.dist - b.dist).slice(0, 6);
  }
  const NO_ROUTE = { '-98': 'too_close', '-99': 'no_route', 3: 'no_route', 4: 'no_route', 5: 'no_route', 6: 'out_of_area' };
  async function routes(sx, sy, ex, ey) {
    const json = await getJson(ODSAY + new URLSearchParams({ SX: sx, SY: sy, EX: ex, EY: ey, OPT: 0, apiKey: spend('route') }));
    const err = Array.isArray(json?.error) ? json.error[0] : json?.error;
    if (!err) return { routes: normalizeOdsay(json).slice(0, 6), reason: '' };
    const code = String(err.code ?? '');
    if (NO_ROUTE[code]) return { routes: [], reason: NO_ROUTE[code] };
    throw fail('provider_error', /apikey|auth|ip|platform/i.test(String(err.message ?? err.msg ?? '')) ? 'odsay_key' : 'odsay_' + (code || 'error'));
  }
  async function fetchArrivals(type, id) {
    if (type === 'subway') return normalizeSubway(await getJson(SUBWAY + encodeURIComponent(spend('subway')) + '/json/realtimeStationArrival/0/20/' + encodeURIComponent(id)));
    if (type === 'gbus') return normalizeGbus(await getJson(GBUS + 'busarrivalservice/v2/getBusArrivalListv2?' + new URLSearchParams({ serviceKey: spend('gbus'), stationId: id, format: 'json' })));
    const json = await getJson(SBUS + new URLSearchParams({ serviceKey: spend('sbus'), arsId: id, resultType: 'json' }));
    const cd = String(json?.msgHeader?.headerCd ?? '0');
    if (cd !== '0' && cd !== '4') throw fail(cd === '7' ? 'quota' : 'provider_error', 'seoul_' + cd);      // 4 = 결과 없음
    return normalizeSbus(json);
  }
  // 받아 둔 것이 있으면 그것을 주되, 그사이 흐른 시간만큼 남은 초를 줄인다. 같은 곳을 동시에 물으면 한 번만 부른다.
  async function arrivals(type, id) {
    const k = type + ':' + id;
    for (const [x, v] of kept) if (now() - v.at > KEEP_MS) kept.delete(x);
    let hit = kept.get(k);
    if (!hit) {
      hit = { at: now(), rows: fetchArrivals(type, id) }; kept.set(k, hit);
      hit.rows.catch(() => { if (kept.get(k) === hit) kept.delete(k); });
    }
    const rows = await hit.rows, gone = (now() - hit.at) / 1000;
    return rows.map((r) => (Number.isFinite(r.etaSec) ? { ...r, etaSec: Math.max(0, Math.round(r.etaSec - gone)) } : r));
  }

  // 돌려주는 값: [상태, 내용]
  return async function api(path, q) {
    const real = Object.fromEntries(Object.entries(keys).map(([k, v]) => [k, !!v]));
    if (path === '/api/health') return [200, { ok: true, real }];
    if (path === '/api/live/health') return [200, { ok: true, real }];
    if (path === '/api/live/geocode') {
      const text = (q.get('q') || '').trim().slice(0, 80);
      return text.length < 2 ? [400, { error: 'bad_query' }] : [200, { mode: 'real', place: await geocode(text) }];
    }
    if (path === '/api/live/address') {
      const lon = num(q, 'lon'), lat = num(q, 'lat');
      return inKorea(lon, lat) ? [200, { mode: 'real', place: await addressAt(lon, lat) }] : [400, { error: 'out_of_range' }];
    }
    if (path === '/api/live/nearby') {
      const lon = num(q, 'lon'), lat = num(q, 'lat');
      if (!inKorea(lon, lat)) return [400, { error: 'out_of_range' }];
      const out = { subway: await nearbySubway(lon, lat), bus: [], mode: { subway: 'real', bus: 'real' } };
      try { out.bus = await nearbyGbus(lon, lat); } catch (e) { out.mode.bus = 'error'; out.busError = e.detail || 'provider_error'; }
      return [200, out];
    }
    if (path === '/api/live/route') {
      const p = ['sx', 'sy', 'ex', 'ey'].map((k) => num(q, k));
      return inKorea(p[0], p[1]) && inKorea(p[2], p[3]) ? [200, { mode: 'real', ...(await routes(...p)) }] : [400, { error: 'out_of_range' }];
    }
    if (path === '/api/live/arrivals') {
      const type = q.get('type'), id = (q.get(type === 'subway' ? 'station' : 'stop') || '').trim();
      const ok = type === 'subway' ? /^[가-힣A-Za-z0-9() .·-]{1,20}$/.test(id) : type === 'sbus' ? /^\d{5}$/.test(id) : type === 'gbus' ? /^\d{1,12}$/.test(id) : false;
      return ok ? [200, { mode: 'real', rows: await arrivals(type, id) }] : [400, { error: 'bad_stop' }];
    }
    return [404, { error: 'not_found' }];
  };
}

export function createServer(env) {
  const api = createApi(env);
  let minute = 0, calls = new Map();
  return http.createServer(async (req, res) => {
    const send = (code, body) => { res.writeHead(code, { 'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store', 'x-content-type-options': 'nosniff' }); res.end(JSON.stringify(body)); };
    if (req.method !== 'GET') { req.resume(); return send(405, { error: 'read_only' }); }
    let path = '';
    try {
      const url = new URL(req.url, 'http://x'); path = url.pathname;
      const m = Math.floor(Date.now() / 60_000); if (m !== minute) { minute = m; calls = new Map(); }
      const from = String(req.headers['x-forwarded-for'] || '').split(',').pop().trim() || req.socket.remoteAddress;
      const n = (calls.get(from) || 0) + 1; calls.set(from, n);
      if (n > PER_MINUTE) return send(429, { error: 'too_many' });
      send(...(await api(path, url.searchParams)));
    } catch (e) {
      const known = !!e.code && !!e.status;
      console.error(`[${new Date().toISOString()}] ${path} → ${known ? e.code + ' (' + e.detail + ')' : 'error'}`);      // 주소·좌표·열쇠는 적지 않는다
      send(known ? e.status : 500, { error: known ? e.code : 'server', detail: known ? e.detail : '' });
    }
  });
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const port = Number(process.env.PORT || 8787);
  createServer(process.env).listen(port, () => console.log('Zegan 피클 서버 · ' + port + ' · 열쇠: ' + (Object.entries(keysOf(process.env)).filter(([, v]) => v).map(([k]) => k).join(', ') || '없음')));
}
