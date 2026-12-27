import assert from 'node:assert/strict';
import test from 'node:test';
import { createApi, createServer } from '../server/index.mjs';

const KEYS = { KAKAO_REST_API_KEY: 'k', REAL_TIME_STATION_ARRIVAL: 's', GYEONGGI_ARR_INFO_BY: 'g', SEOUL_ARR_INFO_BY: 'b', ODSAY_API_KEY: 'o' };
const q = (s) => new URLSearchParams(s);
const TRAIN = { realtimeArrivalList: [{ subwayId: '1004', updnLine: '상행', trainLineNm: '당고개행 - 중앙방면', bstatnNm: '당고개', barvlDt: '300', arvlMsg2: '[4]번째 전역 (안산)', arvlCd: '99' }] };
const mockFetch = (t, reply) => t.mock.method(globalThis, 'fetch', async (url, o) => reply(String(url), o));

test('전철 도착: 모양을 바꾸고, 25초 안에는 다시 묻지 않으며 남은 시간은 줄인다', async (t) => {
  let now = 1e12; const f = mockFetch(t, () => Response.json(TRAIN)), api = createApi(KEYS, () => now);
  const [st, a] = await api('/api/live/arrivals', q('type=subway&station=한대앞'));
  assert.equal(st, 200); assert.equal(a.mode, 'real');
  assert.deepEqual([a.rows[0].name, a.rows[0].key, a.rows[0].toward, a.rows[0].etaSec, a.rows[0].away], ['당고개행', '4호선|상행', '중앙방면', 300, 4]);
  now += 15_000; assert.equal((await api('/api/live/arrivals', q('type=subway&station=한대앞')))[1].rows[0].etaSec, 285);
  assert.equal(f.mock.callCount(), 1);
  now += 11_000; await api('/api/live/arrivals', q('type=subway&station=한대앞')); assert.equal(f.mock.callCount(), 2);
  await Promise.all([1, 2, 3].map(() => api('/api/live/arrivals', q('type=subway&station=사당')))); assert.equal(f.mock.callCount(), 3);
});

test('하루 상한에 닿으면 공공 서버를 부르지 않고, 한국 시각 자정에 다시 센다', async (t) => {
  let now = Date.parse('2026-12-23T12:00:00+09:00'); const f = mockFetch(t, () => Response.json(TRAIN)), api = createApi({ ...KEYS, LIMIT_SUBWAY: '2' }, () => now);
  const ask = (s) => api('/api/live/arrivals', q('type=subway&station=' + s));
  await ask('가'); await ask('나');
  await assert.rejects(ask('다'), (e) => e.code === 'quota' && e.detail === 'daily_subway');
  assert.equal(f.mock.callCount(), 2);
  now = Date.parse('2026-12-24T00:01:00+09:00'); assert.equal((await ask('다'))[0], 200);
});

test('실패는 받아 두지 않고, 열쇠가 없으면 가짜 대신 준비 안 됨을 알린다', async (t) => {
  let ok = false; mockFetch(t, () => (ok ? Response.json(TRAIN) : new Response('x', { status: 500 })));
  const api = createApi(KEYS);
  await assert.rejects(api('/api/live/arrivals', q('type=subway&station=가'))); ok = true;
  assert.equal((await api('/api/live/arrivals', q('type=subway&station=가')))[1].rows.length, 1);
  await assert.rejects(createApi({})('/api/live/arrivals', q('type=subway&station=가')), (e) => e.code === 'no_key');
});

test('길찾기 · 주소 · 근처', async (t) => {
  mockFetch(t, (u) => {
    if (u.includes('odsay')) return Response.json({ result: { path: [{ info: { totalTime: 69, payment: 1950, lastEndStation: '서초' }, subPath: [{ trafficType: 3, sectionTime: 13, distance: 870 }, { trafficType: 1, sectionTime: 38, stationCount: 17, lane: [{ name: '수도권 4호선', subwayCode: 4 }], startName: '한대앞', endName: '사당', passStopList: { stations: [{ stationName: '한대앞' }, { stationName: '중앙' }, { stationName: '사당' }] } }] }] } });
    if (u.includes('address.json')) return Response.json({ documents: [] });
    if (u.includes('keyword.json')) return Response.json({ documents: [{ place_name: '사당역', x: '126.98', y: '37.47' }] });
    if (u.includes('category.json')) return Response.json({ documents: [{ place_name: '한대앞역 4호선', distance: '400' }, { place_name: '한대앞역 수인분당선', distance: '400' }] });
    return new Response('<x>SERVICE ACCESS DENIED ERROR</x>');
  });
  const api = createApi(KEYS);
  const r = (await api('/api/live/route', q('sx=126.8&sy=37.3&ex=127&ey=37.5')))[1];
  assert.deepEqual([r.routes[0].totalMin, r.routes[0].firstWalkMin, r.routes[0].first.next, r.routes[0].legs[1].names[0]], [69, 13, '중앙', '4호선']);
  assert.equal((await api('/api/live/geocode', q('q=사당역')))[1].place.name, '사당역');
  const n = (await api('/api/live/nearby', q('lon=126.8&lat=37.3')))[1];
  assert.deepEqual([n.subway[0].station, n.subway[0].lines, n.mode.bus, n.busError], ['한대앞', ['4호선', '수인분당선'], 'error', 'access_denied']);
});

test('지금 위치의 주소 이름: 도로명 먼저, 없으면 지번, 없으면 비운다', async (t) => {
  let documents = [{ road_address: { address_name: '경기 수원시 장안구 화산로 263' }, address: { address_name: '경기 수원시 장안구 천천동 1' } }], seen = '';
  mockFetch(t, (u) => { seen = u; return Response.json({ documents }); });
  const ask = async () => (await createApi(KEYS)('/api/live/address', q('lon=127.0&lat=37.3')))[1].place;
  assert.deepEqual(await ask(), { name: '경기 수원시 장안구 화산로 263' });
  assert.ok(seen.startsWith('https://dapi.kakao.com/v2/local/geo/coord2address.json?x=127&y=37.3'));
  documents = [{ road_address: null, address: { address_name: '경기 수원시 장안구 천천동 1' } }]; assert.equal((await ask()).name, '경기 수원시 장안구 천천동 1');
  documents = []; assert.equal(await ask(), null);
});

test('이상한 값은 거절한다', async () => {
  const api = createApi(KEYS);
  for (const [p, s] of [['arrivals', 'type=subway&station=<b>'], ['arrivals', 'type=sbus&stop=12'], ['arrivals', 'type=x&stop=1'], ['route', 'sx=0&sy=0&ex=1&ey=1'], ['nearby', ''], ['address', 'lon=0&lat=0'], ['geocode', 'q=a']]) assert.equal((await api('/api/live/' + p, q(s)))[0], 400, p + s);
});

test('보기만 된다: 글 받기, 노래, 알림, 화면 주소가 없고 열쇠가 새지 않는다', async (t) => {
  t.mock.method(console, 'error', () => {});
  const s = createServer({ KAKAO_REST_API_KEY: 'very-secret' }); await new Promise((r) => s.listen(0, '127.0.0.1', r));
  const base = 'http://127.0.0.1:' + s.address().port;
  try {
    const h = await (await fetch(base + '/api/live/health')).text();
    assert.ok(!h.includes('very-secret')); assert.deepEqual(JSON.parse(h).real, { place: true, subway: false, gbus: false, sbus: false, route: false });
    assert.equal((await fetch(base + '/api/pet/now', { method: 'POST', body: '{"title":"x"}' })).status, 405);
    for (const p of ['/api/pet/music', '/api/pet/now', '/api/live/alert', '/live', '/', '/.env']) assert.equal((await fetch(base + p)).status, 404, p);
    assert.equal((await fetch(base + '/api/live/arrivals?type=subway&station=' + encodeURIComponent('가'))).status, 503);
    let last; for (let i = 0; i < 125; i++) last = await fetch(base + '/api/live/health', { headers: { 'x-forwarded-for': '9.9.9.9' } });
    assert.equal(last.status, 429);
  } finally { s.closeAllConnections(); s.close(); }
});
