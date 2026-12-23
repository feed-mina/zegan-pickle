// 공공정보 응답 → 화면과 알림이 함께 쓰는 도착 줄·경로 모양으로 바꾼다. 바깥 호출은 하지 않는다.
const LINE = {
  1001: '1호선', 1002: '2호선', 1003: '3호선', 1004: '4호선', 1005: '5호선', 1006: '6호선', 1007: '7호선', 1008: '8호선', 1009: '9호선',
  1032: 'GTX-A', 1063: '경의중앙', 1065: '공항철도', 1067: '경춘선', 1075: '수인분당', 1077: '신분당', 1081: '경강선', 1092: '우이신설', 1093: '서해선', 1094: '신림선',
};

const clean = (s) => String(s ?? '').replace(/[\r\n\u0000-\u001f]/g, ' ').replace(/\s+/g, ' ').trim();
const num = (v) => (v === '' || v === null || v === undefined ? NaN : Number(v));
const list = (v) => (Array.isArray(v) ? v : v && typeof v === 'object' ? [v] : []);

// 카카오 장소 이름("강남역 2호선") → 전철 도착 정보에 넣을 역 이름("강남").
function stationName(placeName) {
  const first = clean(placeName).split(' ')[0] || '';
  return first.length > 1 && first.endsWith('역') ? first.slice(0, -1) : first;
}
// 걷는 시간(분). 1분에 67m로 잡는다.
const walkMin = (meters) => (Number.isFinite(meters) ? Math.max(1, Math.round(meters / 67)) : 0);

// 수도권 전철 실시간 도착 → 공통 줄.
function normalizeSubway(json) {
  return list(json?.realtimeArrivalList).map((t) => {
    const code = String(t.arvlCd ?? '');
    const msg = clean(t.arvlMsg2);
    const sec = num(t.barvlDt);
    const nth = /\[(\d+)\]번째 전역/.exec(msg);
    let away = NaN;                       // 몇 역 전인지. 0 = 이 역에 들어오는 중, -1 = 떠남
    if (nth) away = Number(nth[1]);
    else if (code === '2') away = -1;
    else if (code === '0' || code === '1') away = 0;
    else if (['3', '4', '5'].includes(code)) away = 1;
    else if (sec > 0) away = Math.max(1, Math.round(sec / 120));
    const lineNm = clean(t.trainLineNm);
    const dash = lineNm.indexOf(' - ');
    const dest = clean(t.bstatnNm) || (dash > 0 ? lineNm.slice(0, dash).replace(/행$/, '') : lineNm);
    const toward = dash > 0 ? lineNm.slice(dash + 3) : '';
    const line = LINE[num(t.subwayId)] || '';
    const updn = clean(t.updnLine);
    return {
      kind: 'T', key: [line, updn].join('|'), name: dest + '행', line, updn, toward,
      etaSec: sec > 0 ? sec : away === 0 ? 0 : NaN, away, seats: NaN, at: clean(t.arvlMsg3),
    };
  }).filter((r) => r.name !== '행' && (Number.isFinite(r.away) || Number.isFinite(r.etaSec)));
}

// 경기 버스 도착 정보(정류소 기준) → 공통 줄. 한 노선에서 가장 먼저 오는 차만 쓴다.
function normalizeGbus(json) {
  return list(json?.response?.msgBody?.busArrivalList).map((b) => {
    const min = num(b.predictTime1), sec = num(b.predictTimeSec1);
    const seats = num(b.remainSeatCnt1);
    return {
      kind: 'B', key: clean(b.routeName), name: clean(b.routeName), line: clean(b.routeDestName), updn: '', toward: clean(b.routeDestName),
      etaSec: sec > 0 ? sec : min > 0 ? min * 60 : NaN, away: num(b.locationNo1), seats: seats >= 0 ? seats : NaN, at: clean(b.stationNm1),
    };
  }).filter((r) => r.name && (Number.isFinite(r.away) || Number.isFinite(r.etaSec)));
}

// 서울 버스 도착 정보(정류소 고유번호 arsId 기준) → 공통 줄. 첫째·둘째 차를 각각 한 줄로.
//   arrmsg 예: "3분12초후[2번째 전]", "곧 도착", "운행종료", "출발대기"
function parseArrmsg(msg) {
  const m = clean(msg);
  if (!m || /운행종료|출발대기|회차대기|정보 ?없음/.test(m)) return null;
  if (/곧 ?도착/.test(m)) return { etaSec: 30, away: 0 };
  const t = /(?:(\d+)분)?\s*(?:(\d+)초)?\s*후/.exec(m);
  const n = /\[(\d+)번째 ?전\]/.exec(m);
  const sec = t && (t[1] || t[2]) ? Number(t[1] || 0) * 60 + Number(t[2] || 0) : NaN;
  const away = n ? Number(n[1]) : NaN;
  return Number.isFinite(sec) || Number.isFinite(away) ? { etaSec: sec, away } : null;
}
function normalizeSbus(json) {
  const out = [];
  for (const b of list(json?.msgBody?.itemList)) {
    const name = clean(b.rtNm);
    if (!name) continue;
    for (const msg of [b.arrmsg1, b.arrmsg2]) {
      const a = parseArrmsg(msg);
      if (a) out.push({ kind: 'B', key: name, name, line: clean(b.adirection), updn: '', toward: clean(b.adirection), etaSec: a.etaSec, away: a.away, seats: NaN, at: clean(b.stNm) });
    }
  }
  return out;
}

// ODsay 지하철 노선 번호 → 서울 실시간 도착의 노선 이름(LINE 값과 같게). 확인하지 못한 번호는 이름으로 비교한다.
const ODSAY_LINE = { 1: '1호선', 2: '2호선', 3: '3호선', 4: '4호선', 5: '5호선', 6: '6호선', 7: '7호선', 8: '8호선', 9: '9호선',
  101: '공항철도', 104: '경의중앙', 108: '경춘선', 109: '신분당', 112: '경강선', 113: '우이신설', 114: '서해선', 116: '수인분당', 117: '신림선' };
const lineKey = (s) => clean(s).replace(/^수도권\s*/, '').replace(/[.·\s]/g, '').replace(/선$/, '');
const sameLine = (a, b) => !!a && !!b && lineKey(a) === lineKey(b);

// ODsay 대중교통 길찾기 응답 → 경로 목록. 첫 번째로 타는 차(first)를 실시간 도착과 잇는 데 쓴다.
function normalizeOdsay(json) {
  return list(json?.result?.path).map((p, i) => {
    const info = p.info || {};
    const subs = list(p.subPath);
    const legs = subs.map((s) => {
      const t = num(s.trafficType), lanes = list(s.lane);
      const kind = t === 1 ? 'T' : t === 2 ? 'B' : 'W';
      const names = kind === 'B' ? lanes.map((l) => clean(l.busNo)).filter(Boolean) : kind === 'T' ? lanes.map((l) => ODSAY_LINE[num(l.subwayCode)] || clean(l.name).replace(/^수도권\s*/, '')).filter(Boolean) : [];
      const leg = { kind, min: Math.max(0, Math.round(num(s.sectionTime) || 0)), from: clean(s.startName), to: clean(s.endName), names, stops: num(s.stationCount) || 0, raw: s };
      if (kind === 'W') { const m = Math.round(num(s.distance)); if (m > 0) leg.m = m; }
      else {
        // 지나는 정류장·역 이름(타는 곳과 내리는 곳은 뺀다). 경로 판에서 펼쳐 보여 준다.
        const pass = list(s.passStopList?.stations).map((x) => clean(x?.stationName)).filter(Boolean);
        if (pass.length > 2) leg.pass = pass.slice(1, -1).slice(0, 60);
        if (kind === 'T' && clean(s.way)) leg.way = clean(s.way);
      }
      return leg;
    }).filter((l) => l.kind !== 'W' || l.min > 0);
    const ride = legs.find((l) => l.kind !== 'W');
    if (!ride) return null;
    const s = ride.raw;
    const firstWalk = legs[0] && legs[0].kind === 'W' ? legs[0].min : 0;
    const stations = list(s.passStopList?.stations);
    const city = String(s.startStationCityCode ?? '');
    let first;
    if (ride.kind === 'T') first = { type: 'subway', station: stationName(ride.from + '역') || ride.from, line: ride.names[0] || '', next: clean(stations[1]?.stationName), way: clean(s.way) };
    else if (city === '1000') first = { type: 'sbus', stop: String(s.startArsID ?? '').replace(/\D/g, ''), names: ride.names };
    else first = { type: 'gbus', stop: String(s.startLocalStationID ?? '').replace(/\D/g, ''), names: ride.names };
    const rides = legs.filter((l) => l.kind !== 'W');
    return {
      id: 'r' + i, totalMin: Math.round(num(info.totalTime) || legs.reduce((n, l) => n + l.min, 0)), fare: num(info.payment) || 0,
      transfers: Math.max(0, rides.length - 1), walkM: num(info.totalWalk) || 0, firstWalkMin: firstWalk, from: ride.from, to: clean(info.lastEndStation) || rides[rides.length - 1].to,
      legs: legs.map(({ raw, ...l }) => l), first,
    };
  }).filter((r) => r && r.first && (r.first.type === 'subway' ? r.first.station : r.first.stop));
}

export { clean, stationName, walkMin, normalizeSubway, normalizeGbus, normalizeSbus, parseArrmsg, normalizeOdsay };
