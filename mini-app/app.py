"""Zegan 피클 미니앱 백엔드 (Flask, 파일 하나).

하는 일
  1) 저장: 구간과 알림 계획을 쓰는 사람마다 따로 둔다(DATA_DIR/zegan.db).
  2) 중계: 도착 정보·길찾기·주소 찾기를 이 앱 전용 서버(server/)에 물어보고 돌려준다. 공공정보 열쇠는 그 서버에만 있다.
  3) 알림: api/guide 가 「몇 시에 무엇을 예약할지」를 알려 주고, 피클이 그대로 예약한다. 예약한 것은 api/alert/synced 로 표시한다.

지키는 것: 정해 둔 서버 한 곳에 「보기」만 한다. 검색한 주소는 저장하지 않는다. 사용자가 「자주 쓰는 곳」으로 고른 곳만 이름과 위치를 남긴다. 피클이 넣어 준 위치는 화면이 읽는 순간 지우고, 안 읽어도 5분이 지나면 쓰지 않고 지운다.
"""
import hashlib
import inspect
import json
import math
import os
import re
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request

from flask import Flask, g, jsonify, request

VERSION = "3.2.0"
HERE = os.path.dirname(os.path.abspath(__file__))
# 저장 파일은 화면 파일이 나가는 폴더 밖에 둔다.
DATA_DIR = os.environ.get("DATA_DIR") or os.path.join(os.path.dirname(HERE), ".zegan-data")
DB_PATH = os.path.join(DATA_DIR, "zegan.db")
SERVER = (os.environ.get("ZEGAN_SERVER") or "https://zegan-pickle.srv2260120.hstgr.cloud").rstrip("/")

KST = 9 * 3600
SPARE_MIN = 5        # 도착 시각 기준에서 빼 두는 여유(화면과 같은 값)
LEAD_LEAVE = 10      # 「늦어도 나갈 시각」 몇 분 전에 알릴지
LEAD_RIDE = 6        # 차에 맞춰 나갈 때까지 몇 분 남았을 때부터 알릴지. 5분마다 살피니 그보다 길어야 한다
LEAD_ALIGHT = 5      # 내리기 몇 분 전에 알릴지
MAX_PLANS = 4
MAX_SPAN = 120       # 한 알림이 살피는 가장 긴 시간대(분)
MAX_PER_DAY = 3      # 시간대 알림 하나가 하루에 보내는 가장 많은 횟수

app = Flask(__name__, static_folder=None)
app.config["MAX_CONTENT_LENGTH"] = 300_000
os.umask(0o077)


# ── 저장 ────────────────────────────────────────────────
def db():
    if "db" not in g:
        os.makedirs(DATA_DIR, exist_ok=True)
        g.db = sqlite3.connect(DB_PATH, timeout=10)
        g.db.execute("CREATE TABLE IF NOT EXISTS kv (who TEXT, k TEXT, v TEXT NOT NULL, PRIMARY KEY (who, k))")
    return g.db


@app.teardown_appcontext
def close_db(_err):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def who():
    """피클이 붙여 주는 사용자 값으로 저장 칸을 나눈다. 없으면(내 컴퓨터에서 시험할 때) 따로 둔 한 칸을 쓴다."""
    uid = (request.headers.get("X-User") or "").strip()
    return "u:" + hashlib.sha256(uid.encode()).hexdigest()[:32] if uid else "local"


def get(k, default=None):
    row = db().execute("SELECT v FROM kv WHERE who = ? AND k = ?", (who(), k)).fetchone()
    return json.loads(row[0]) if row else default


def put(k, v):
    db().execute("INSERT OR REPLACE INTO kv (who, k, v) VALUES (?, ?, ?)", (who(), k, json.dumps(v, ensure_ascii=False)))
    db().commit()


def body():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def bad(code, status=400, **more):
    return jsonify(error=code, **more), status


# ── 전용 서버 부르기 ────────────────────────────────────
class ServerError(Exception):
    def __init__(self, code, detail=""):
        super().__init__(code)
        self.code, self.detail = code, detail


def call_server(path, params=None):
    url = SERVER + "/api/live/" + path + ("?" + urllib.parse.urlencode(params) if params else "")
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "zegan-pickle/" + VERSION})
    try:
        with urllib.request.urlopen(req, timeout=12) as res:
            data = json.loads(res.read(2_000_000).decode("utf-8"))
        if not isinstance(data, dict):
            raise ServerError("server", "not_json")
        return data
    except urllib.error.HTTPError as e:
        try:
            data = json.loads(e.read(4000).decode("utf-8"))
        except ValueError:
            data = None
        if not isinstance(data, dict):            # 서버 대신 앞단이 답한 것(아직 안 올렸거나 꺼져 있음)
            raise ServerError("unreachable")
        raise ServerError(str(data.get("error") or "server"), str(data.get("detail") or ""))
    except (urllib.error.URLError, TimeoutError, OSError):
        raise ServerError("unreachable")
    except ValueError:
        raise ServerError("unreachable")


ALLOWED = {"health": (), "geocode": ("q",), "address": ("lon", "lat"), "nearby": ("lon", "lat"), "route": ("sx", "sy", "ex", "ey"), "arrivals": ("type", "station", "stop")}


@app.get("/api/live/<name>")
def live(name):
    if name not in ALLOWED:
        return bad("not_found", 404)
    params = {k: request.args[k][:120] for k in ALLOWED[name] if k in request.args}
    try:
        return jsonify(call_server(name, params))
    except ServerError as e:
        return bad(e.code, 502, detail=e.detail)


# ── 화면 상태 ───────────────────────────────────────────
def alert_view():
    """화면에 보일 알림. on = 피클이 예약까지 마친 것, leftover = 화면에서 껐지만 피클 예약이 아직 남은 수."""
    plans, synced, a = get("plans", []), get("synced", []), current_alight(time.time())
    return {"plans": [{**p, "on": p["id"] in synced} for p in plans], "alight": a, "leftover": len(set(synced) - {p["id"] for p in plans}),
            "max": MAX_PLANS, "span": MAX_SPAN, "per_day": MAX_PER_DAY}


@app.get("/api/state")
def state():
    return jsonify(version=VERSION, store=get("store", {"trip": None, "favs": []}), places=get("places", []), alerts=alert_view(), now=int(time.time()))


@app.post("/api/state")
def save_state():
    d = body()
    trip, favs = d.get("trip"), d.get("favs")
    if not (trip is None or isinstance(trip, dict)) or not isinstance(favs, list) or len(favs) > 8 or not all(isinstance(f, dict) for f in favs):
        return bad("bad_state")
    put("store", {"trip": trip, "favs": favs})
    return jsonify(ok=True)


# ── 자주 쓰는 곳(집·회사 …) ───────────────────────────
MAX_PLACES = 8


def in_korea(lon, lat):
    return not any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in (lon, lat)) and 124 <= lon <= 132 and 33 <= lat <= 39


@app.post("/api/places")
def save_places():
    items = body().get("places")
    if not isinstance(items, list) or len(items) > MAX_PLACES:
        return bad("bad_places")
    out = []
    for p in items:
        label = short(p.get("label"), 10) if isinstance(p, dict) else ""
        if not label or not in_korea(p.get("lon"), p.get("lat")):
            return bad("bad_places")
        out.append({"label": label, "name": short(p.get("name"), 60), "lon": p["lon"], "lat": p["lat"]})
    if len({p["label"] for p in out}) != len(out):
        return bad("bad_places")
    put("places", out)
    return jsonify(places=out)


# ── 피클이 넣어 주는 지금 위치 ─────────────────────────
HERE_KEEP = 300


def drop(k):
    db().execute("DELETE FROM kv WHERE who = ? AND k = ?", (who(), k))
    db().commit()


@app.post("/api/here")
def put_here():
    """폰이 미니앱에 위치를 주지 않을 때, 사용자가 부탁하면 피클이 대신 넣는다."""
    d = body()
    lon, lat = d.get("lon"), d.get("lat")
    if not in_korea(lon, lat):
        return bad("bad_place", hint="lon 은 경도(124~132), lat 은 위도(33~39) 숫자예요.")
    put("here", {"lon": lon, "lat": lat, "at": time.time()})
    return jsonify(ok=True)


@app.get("/api/here")
def take_here():
    h = get("here")
    if h:
        drop("here")
    fresh = h and 0 <= time.time() - h["at"] <= HERE_KEEP
    return jsonify(place={"lon": h["lon"], "lat": h["lat"]} if fresh else None)


# ── 알림 계획 ───────────────────────────────────────────
HHMM = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


def minutes(s):
    m = HHMM.match(str(s or ""))
    return int(m[1]) * 60 + int(m[2]) if m else None


def short(s, n):
    return re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f]", " ", str(s or ""))).strip()[:n]


def whole(v, lo, hi):
    """lo~hi 사이 정수. 숫자가 아니면 None."""
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        return None
    return max(lo, min(hi, round(v)))


def clean_plan(p):
    """화면이 보낸 알림 하나를 검사해 필요한 값만 남긴다. 이상하면 None."""
    if not isinstance(p, dict) or not re.fullmatch(r"[a-z0-9]{1,12}", str(p.get("id") or "")):
        return None
    days = p.get("days")
    if not isinstance(days, list) or not days or not all(type(x) is int and 0 <= x <= 6 for x in days):
        return None
    out = {"id": p["id"], "name": short(p.get("name"), 24) or "구간", "days": sorted(set(days))}
    if p.get("kind") == "leave":            # 도착 시각 기준: 늦어도 나갈 시각 전에 한 번
        total = whole(p.get("total"), 1, 600)
        if minutes(p.get("target")) is None or total is None:
            return None
        return {**out, "kind": "leave", "target": p["target"], "total": total}
    if p.get("kind") == "ride":             # 지금 출발 기준: 정한 시간대에 차가 맞을 때
        kind, stop = p.get("type"), str(p.get("stop") or "").strip()
        start, end, walk = minutes(p.get("from")), minutes(p.get("to")), whole(p.get("walk"), 0, 60)
        ok = re.fullmatch(r"[가-힣A-Za-z0-9() .·-]{1,20}", stop) if kind == "subway" else re.fullmatch(r"\d{5}", stop) if kind == "sbus" else re.fullmatch(r"\d{1,12}", stop) if kind == "gbus" else None
        if not ok or start is None or end is None or walk is None or not 0 < end - start <= MAX_SPAN:
            return None
        keys = [short(k, 30) for k in p.get("keys") or [] if isinstance(k, str)][:6] if isinstance(p.get("keys") or [], list) else []
        m = p.get("match") if isinstance(p.get("match"), dict) else None
        match = {"line": short(m.get("line"), 20), "next": short(m.get("next"), 20)} if m else None
        return {**out, "kind": "ride", "type": kind, "stop": stop, "keys": keys, "match": match, "walk": walk, "from": p["from"], "to": p["to"]}
    return None


@app.post("/api/alerts")
def save_alerts():
    items = body().get("plans")
    if not isinstance(items, list) or len(items) > MAX_PLANS:
        return bad("bad_plans")
    plans = [clean_plan(p) for p in items]
    if None in plans or len({p["id"] for p in plans}) != len(plans):
        return bad("bad_plans")
    put("plans", plans)
    return jsonify(alert_view())


def current_alight(now):
    a = get("alight")
    return a if a and a.get("at", 0) > now else None


@app.post("/api/alight")
def save_alight():
    """「내릴 때 알려 주기」. 한 번에 하나만 둔다. at 은 내리는 예상 시각(초)."""
    a = body().get("alight")
    if a is None:
        put("alight", None)
        return jsonify(alert_view())
    at = whole(a.get("at"), 0, 1 << 40) if isinstance(a, dict) else None
    now = time.time()
    if at is None or not now + (LEAD_ALIGHT + 2) * 60 < at < now + 6 * 3600:
        return bad("bad_alight")
    put("alight", {"key": short(a.get("key"), 400), "at": at, "name": short(a.get("name"), 30) or "내리는 곳", "ride": short(a.get("ride"), 20), "on": False})
    return jsonify(alert_view())


# ── 알림 계산 ───────────────────────────────────────────
def kst(sec):
    return time.gmtime(sec + KST)


def hm(sec):
    return time.strftime("%H:%M", kst(sec))


def weekday(sec):
    return (kst(sec).tm_wday + 1) % 7        # 0 = 일요일(화면과 같은 번호)


def day_start(sec):
    return (int(sec) + KST) // 86400 * 86400 - KST


def when_text(sec_left):
    n = math.ceil(sec_left / 60)
    return "지금" if n <= 0 else f"{n}분 뒤"


def leave_text(plan, now, target):
    leave = target - (plan["total"] + SPARE_MIN) * 60
    head = "지금 나가야 해요" if leave - now <= 30 else f"{when_text(leave - now)} 나가야 해요"
    return f"⏰ {head} · {plan['name']}\n{plan['target']} 도착하려면 늦어도 {hm(leave)}에 출발 (가는 데 약 {plan['total']}분)"


def leave_schedule(plan):
    """도착 시각 알림을 예약할 요일과 시각. 자정을 넘으면 요일이 하루 당겨진다."""
    at = minutes(plan["target"]) - plan["total"] - SPARE_MIN - LEAD_LEAVE
    back = -(at // 1440)
    at %= 1440
    return sorted((d - back) % 7 for d in plan["days"]), f"{at // 60:02d}:{at % 60:02d}"


def line_key(s):
    s = re.sub(r"^수도권\s*", "", str(s or ""))
    return re.sub(r"선$", "", re.sub(r"[.·\s]", "", s))


def pick_rows(rows, plan):
    """고른 노선·방향만 남긴다. 화면(L.pickRows)과 같은 규칙."""
    if plan["keys"]:
        return [r for r in rows if r.get("key") in plan["keys"]]
    m = plan.get("match")
    if not m:
        return rows
    line = [r for r in rows if line_key(r.get("line")) == line_key(m["line"]) != ""]
    toward = [r for r in line if m["next"] and re.sub(r"방면$", "", str(r.get("toward") or "")).strip() == m["next"]]
    return toward or line


def check_ride(plan, now, rows):
    """지금 출발 기준. 걸어가서 탈 수 있고 나갈 때까지 LEAD_RIDE 분 안으로 남은 가장 빠른 차 한 대."""
    found = []
    for r in pick_rows(rows, plan):
        eta = r.get("etaSec")
        if r.get("away") == -1 or not isinstance(eta, (int, float)) or not math.isfinite(eta):
            continue
        spare = eta - plan["walk"] * 60
        if 0 <= spare <= LEAD_RIDE * 60:
            found.append((eta, spare, r))
    if not found:
        return None
    eta, spare, r = min(found, key=lambda x: x[0])
    bus = r.get("kind") == "B"
    name = short(r.get("name"), 20) + ("번" if bus else "")
    away = r.get("away")
    where = f" · {round(away)}{'정류장' if bus else '역'} 전" if isinstance(away, (int, float)) and math.isfinite(away) and away > 0 else ""
    text = f"{'🚌' if bus else '🚇'} {when_text(spare)} 나가면 {name}을 타요 · {plan['name']}\n{math.ceil(eta / 60)}분 뒤 도착{where} · 타는 곳까지 걸어서 {plan['walk']}분"
    return f"ride:{plan['id']}:{r.get('key')}", eta + 60, text


def ride_active(plan, now):
    t = kst(now)
    return weekday(now) in plan["days"] and minutes(plan["from"]) <= t.tm_hour * 60 + t.tm_min < minutes(plan["to"])


TEST_TEXT = "🔔 Zegan 시험 알림이에요. 이 글이 보이면 연결된 거예요."


@app.get("/api/alert/test")
def alert_test():
    return jsonify(message=TEST_TEXT)


@app.get("/api/alert/due")
def alert_due():
    """예약된 시각에 피클이 부른다. 그사이 화면에서 끈 알림이면 send 가 false 다."""
    now, pid = time.time(), request.args.get("id", "")
    if pid == "alight":
        a = current_alight(now)
        return jsonify(send=bool(a), message=alight_text(a, now) if a else "")
    plan = next((p for p in get("plans", []) if p["id"] == pid and p["kind"] == "leave"), None)
    for shift in (0, 1):
        target = day_start(now) + shift * 86400 + (minutes(plan["target"]) * 60 if plan else 0)
        leave = target - ((plan["total"] if plan else 0) + SPARE_MIN) * 60
        if plan and weekday(target) in plan["days"] and -15 * 60 <= leave - now <= 40 * 60:
            return jsonify(send=True, message=leave_text(plan, now, target))
    return jsonify(send=False, message="")


def alight_text(a, now):
    ride = f" ({a['ride']})" if a.get("ride") else ""
    return f"🔔 {when_text(a['at'] - now)} 내려요 · {a['name']}{ride}\n예상 시각 {hm(a['at'])}"


@app.post("/api/alert/synced")
def alert_synced():
    """피클이 예약을 마친 뒤, 지금 예약돼 있는 알림 id 를 모두 적어 보낸다."""
    ids = body().get("ids")
    if not isinstance(ids, list) or not all(isinstance(x, str) for x in ids):
        return bad("bad_ids", hint='{"ids": ["예약돼 있는 id", ...]}')
    known = {p["id"] for p in get("plans", [])}
    put("synced", sorted(set(ids) & known))
    a = get("alight")
    if a:
        put("alight", {**a, "on": "alight" in ids})
    return jsonify(alert_view())


# 시간대 알림은 5분마다 살펴야 한다. 피클의 check.sh 는 미니앱을 부를 수 없어서(읽기 전용), 계산을 통째로 넣어 전용 서버만 본다.
def ride_script(plan):
    funcs = [minutes, short, kst, hm, weekday, day_start, when_text, line_key, pick_rows, check_ride, ride_active]
    return f"""#!/bin/sh
# 0 = 보낼 말 있음(state/alert.json) · 1 = 조용히 · 2 = 확인하지 못함.  Zegan 도착 정보 서버에 보기만 한다.
python3 - <<'PY'
import json, math, os, re, sys, time, urllib.parse, urllib.request
KST, LEAD_RIDE, MAX_PER_DAY = {KST}, {LEAD_RIDE}, {MAX_PER_DAY}
HHMM = re.compile({HHMM.pattern!r})
PLAN = json.loads({json.dumps(plan)!r})
URL = {SERVER + "/api/live/arrivals?"!r} + urllib.parse.urlencode({{"type": PLAN["type"], "station" if PLAN["type"] == "subway" else "stop": PLAN["stop"]}})


{chr(10).join(inspect.getsource(f) + chr(10) for f in funcs)}
now = time.time()
if not ride_active(PLAN, now):
    sys.exit(1)
try:
    try:
        with open("state/sent.json", encoding="utf-8") as f:
            sent = json.load(f)
    except (OSError, ValueError):
        sent = {{}}
    today = str(day_start(now))
    if sent.get("day") != today:
        sent = {{"day": today, "count": 0, "marks": {{}}}}
    if sent["count"] >= MAX_PER_DAY:
        sys.exit(1)
    with urllib.request.urlopen(urllib.request.Request(URL, headers={{"User-Agent": "zegan-pickle-check"}}), timeout=15) as res:
        data = json.loads(res.read().decode("utf-8"))
    hit = check_ride(PLAN, now, data["rows"]) if data.get("mode") == "real" else None
    if not hit or sent["marks"].get(hit[0], 0) > now:
        sys.exit(1)
    mark, keep, text = hit
    sent["marks"][mark] = now + keep
    sent["count"] += 1
    os.makedirs("state", exist_ok=True)
    for name, value in (("sent", sent), ("alert", {{"message": text}})):
        with open("state/" + name + ".json", "w", encoding="utf-8") as f:
            json.dump(value, f, ensure_ascii=False)
    print(text)
except Exception as e:
    print("check failed:", type(e).__name__, file=sys.stderr)
    sys.exit(2)
PY
"""


DAYS = "일월화수목금토"


def guide_items():
    out, a = [], current_alight(time.time())
    for p in get("plans", []):
        if p["kind"] == "leave":
            days, at = leave_schedule(p)
            out.append({"id": p["id"], "title": "🚏 Zegan " + p["name"] + " " + p["target"] + " 도착", "how": "fixed", "days": "".join(DAYS[d] for d in days), "time": at,
                        "message_if_call_fails": f"⏰ {LEAD_LEAVE}분 뒤 나가야 해요 · {p['name']} ({p['target']} 도착)"})
        else:
            out.append({"id": p["id"], "title": "🚏 Zegan " + p["name"] + " " + p["from"] + "~" + p["to"], "how": "watch", "every": "5m", "days": "".join(DAYS[d] for d in p["days"]),
                        "from": p["from"], "to": p["to"], "check.sh": ride_script(p)})
    if a:
        out.append({"id": "alight", "title": "🔔 Zegan 내릴 때 · " + a["name"], "how": "once", "time": hm(max(time.time(), a["at"] - LEAD_ALIGHT * 60)), "message_if_call_fails": f"🔔 곧 내려요 · {a['name']} (예상 {hm(a['at'])})"})
    return out


GUIDE = '''Zegan 미니앱 사용법 (피클이 읽는 글)

사용자는 아래처럼 짧게 말한다. 사용자에게 주소나 명령을 보여 주지 말고 결과만 쉬운 말로 알린다. 시각은 모두 한국 시각이다.

■ "시험 알림을 한 번 보내 줘"
`mini-app call <이 미니앱 id> GET api/alert/test` 의 message 를 그대로 보낸다. 지어낸 글을 보내지 않는다. 부르지 못했으면 못 불렀다고 말한다.

■ "내 지금 위치를 넣어 줘"
사용자의 지금 위치를 확인해 `POST api/here` 에 {"lon": 경도 숫자, "lat": 위도 숫자} 로 한 번 넣는다. 채팅이나 다른 곳에 좌표를 남기지 않는다. 넣었으면 미니앱으로 돌아가라고 알리고, 위치를 모르면 모른다고 말한다.

■ "알림을 맞춰 줘"
아래 items 와 피클의 Zegan 예약 작업이 똑같아지게 한다. 어떤 방식으로 할지 사용자에게 되묻지 않는다.
1. items 에 없는 Zegan 예약 작업은 지운다. 이미 똑같이 있는 것은 그대로 둔다.
2. how 가 fixed 인 것: 적힌 요일(days)의 time 에 한 번씩 깨어나는 반복 예약을 만든다. 5분마다 살피지 않는다.
   how 가 once 인 것: 오늘 time 에 한 번만 깨어나는 예약을 만든다.
   깨어나면 `mini-app call <id> GET api/alert/due?id=<item 의 id>` 를 불러 send 가 true 면 message 를 그대로 보내고, false 면 조용히 끝낸다. 부르지 못하면 message_if_call_fails 를 보낸다.
3. how 가 watch 인 것: `check.sh` 를 그 item 의 글 그대로 만들고 5분마다 도는 예약으로 등록한다. check.sh 는 미니앱을 부르지 않고 Zegan 도착 정보 서버에 보기만 한다. 종료 코드 0 일 때만 깨어나 `state/alert.json` 의 message 를 그대로 보낸다.
   한 번 실행해 보고 종료 코드가 2 면 등록하지 않는다. 이때는 사용자에게 "시간대 알림은 아직 안 돼요. 구간을 도착 시각 기준으로 바꾸면 알림을 받을 수 있어요" 라고 알린다.
4. 예약돼 있는 item 의 id 를 모두 모아 `POST api/alert/synced` 에 {"ids": [...]} 로 보낸다. 그래야 미니앱에 켜짐으로 나온다. 등록하지 못한 id 는 넣지 않는다.
5. 무엇이 몇 시에 오는지 한두 줄로 알린다.

■ "내릴 때 알림을 맞춰 줘"
"알림을 맞춰 줘"와 똑같이 한다.

■ "출발 알림을 꺼 줘"
Zegan 예약 작업을 모두 지우고 `POST api/alert/synced` 에 {"ids": []} 를 보낸다. 미니앱과 저장한 구간은 그대로 둔다.
'''


@app.get("/api/guide")
def guide():
    return jsonify(guide=GUIDE, items=guide_items())
