"""Zegan 피클 미니앱 백엔드 (Flask, 파일 하나).

하는 일
  1) 저장: 구간과 알림 계획을 쓰는 사람마다 따로 둔다(DATA_DIR/zegan.db).
  2) 중계: 도착 정보·길찾기·주소 찾기를 이 앱 전용 서버(server/)에 물어보고 돌려준다. 공공정보 열쇠는 그 서버에만 있다.
  3) 알림 계산: 피클 예약 작업이 api/alert/check 를 부르면 「지금 보낼 말」이 있는지 알려 준다.

지키는 것: 정해 둔 서버 한 곳에 「보기」만 한다. 좌표와 주소 검색어는 저장하지 않는다.
"""
import hashlib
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

VERSION = "2.0.1"
HERE = os.path.dirname(os.path.abspath(__file__))
# 저장 파일은 화면 파일이 나가는 폴더 밖에 둔다.
DATA_DIR = os.environ.get("DATA_DIR") or os.path.join(os.path.dirname(HERE), ".zegan-data")
DB_PATH = os.path.join(DATA_DIR, "zegan.db")
SERVER = (os.environ.get("ZEGAN_SERVER") or "https://zegan-pickle.srv1869569.hstgr.cloud").rstrip("/")

KST = 9 * 3600
SPARE_MIN = 5        # 도착 시각 기준에서 빼 두는 여유(화면과 같은 값)
LEAD_LEAVE = 10      # 「늦어도 나갈 시각」 몇 분 전부터 알릴지
LEAD_RIDE = 6        # 차에 맞춰 나갈 때까지 몇 분 남았을 때부터 알릴지. 피클 예약 작업이 5분마다 도니 그보다 길어야 한다
LEAD_ALIGHT = 8      # 내리기 몇 분 전부터 알릴지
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


ALLOWED = {"health": (), "geocode": ("q",), "nearby": ("lon", "lat"), "route": ("sx", "sy", "ex", "ey"), "arrivals": ("type", "station", "stop")}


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
    return {"plans": get("plans", []), "alight": current_alight(time.time()), "last_check": get("last_check", 0),
            "max": MAX_PLANS, "span": MAX_SPAN, "per_day": MAX_PER_DAY}


@app.get("/api/state")
def state():
    return jsonify(version=VERSION, store=get("store", {"trip": None, "favs": []}), alerts=alert_view(), now=int(time.time()))


@app.post("/api/state")
def save_state():
    d = body()
    trip, favs = d.get("trip"), d.get("favs")
    if not (trip is None or isinstance(trip, dict)) or not isinstance(favs, list) or len(favs) > 8 or not all(isinstance(f, dict) for f in favs):
        return bad("bad_state")
    put("store", {"trip": trip, "favs": favs})
    return jsonify(ok=True)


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
    if at is None or not now + 60 < at < now + 6 * 3600:
        return bad("bad_alight")
    put("alight", {"key": short(a.get("key"), 400), "at": at, "name": short(a.get("name"), 30) or "내리는 곳", "ride": short(a.get("ride"), 20), "sent": False})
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


def check_leave(plan, now):
    """도착 시각 기준. 늦어도 나갈 시각 LEAD_LEAVE 분 전부터 1분 뒤까지. 돌려주는 값: (한 번만 보내기 표시, 유지 시간, 할 말)"""
    for shift in (0, 1):                     # 자정 근처에는 내일 도착할 것을 오늘 밤에 알린다
        target = day_start(now) + shift * 86400 + minutes(plan["target"]) * 60
        leave = target - (plan["total"] + SPARE_MIN) * 60
        if weekday(target) in plan["days"] and -60 <= leave - now <= LEAD_LEAVE * 60:
            text = f"⏰ {when_text(leave - now)} 나가야 해요 · {plan['name']}\n{plan['target']} 도착하려면 늦어도 {hm(leave)}에 출발 (가는 데 약 {plan['total']}분)"
            return f"leave:{plan['id']}:{target}", 86400, text
    return None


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


@app.get("/api/alert/check")
def alert_check():
    """피클 예약 작업이 5분마다 부른다. 보낼 말이 있으면 messages 에 담고, 같은 말은 다시 주지 않는다."""
    now = time.time()
    if request.args.get("test") == "1":
        return jsonify(send=True, messages=["🔔 Zegan 시험 알림이에요. 이 글이 보이면 연결된 거예요."], errors=[], at=int(now))
    messages, errors = [], []
    sent = {k: v for k, v in get("sent", {}).items() if v > now}
    today = f"count:{day_start(now)}:"

    def push(mark, keep, text):
        if mark in sent:
            return False
        sent[mark] = now + keep
        messages.append(text)
        return True

    alight = current_alight(now)
    if alight and not alight.get("sent") and alight["at"] - now <= LEAD_ALIGHT * 60:
        ride = f" ({alight['ride']})" if alight.get("ride") else ""
        messages.append(f"🔔 {when_text(alight['at'] - now)} 내려요 · {alight['name']}{ride}\n예상 시각 {hm(alight['at'])}")
        put("alight", {**alight, "sent": True})

    for plan in get("plans", []):
        if plan["kind"] == "leave":
            hit = check_leave(plan, now)
            if hit:
                push(*hit)
            continue
        if not ride_active(plan, now):
            continue
        used = [k for k in sent if k.startswith(today + plan["id"] + ":")]
        if len(used) >= MAX_PER_DAY:
            continue
        try:
            data = call_server("arrivals", {"type": plan["type"], "station" if plan["type"] == "subway" else "stop": plan["stop"]})
        except ServerError as e:
            errors.append(e.code)
            continue
        if data.get("mode") != "real":       # 가상 정보로는 알리지 않는다
            errors.append("mock")
            continue
        hit = check_ride(plan, now, [r for r in data.get("rows") or [] if isinstance(r, dict)])
        if hit and push(*hit):
            sent[f"{today}{plan['id']}:{len(used)}"] = day_start(now) + 86400
    put("sent", sent)
    put("last_check", int(now))
    return jsonify(send=bool(messages), messages=messages, errors=sorted(set(errors)), at=int(now))


CHECK_SH = r'''#!/bin/sh
# 0 = 보낼 말 있음(state/alert.json 에 적어 둠) · 1 = 조용히 · 2 = 확인하지 못함
python3 - <<'PY'
import json, os, subprocess, sys
APP = "__APP_ID__"
try:
    out = subprocess.run(["mini-app", "call", APP, "GET", "api/alert/check"], capture_output=True, text=True, timeout=60).stdout
    res = json.loads(out[out.index("{"):out.rindex("}") + 1])
    data = res.get("data") if isinstance(res.get("data"), dict) else res
    body = data.get("body", data)
    body = json.loads(body) if isinstance(body, str) else body
    send, messages = body["send"], body["messages"]
except Exception as e:
    print("check failed:", type(e).__name__, file=sys.stderr)
    sys.exit(2)
if not send:
    sys.exit(1)
os.makedirs("state", exist_ok=True)
with open("state/alert.json", "w", encoding="utf-8") as f:
    json.dump({"messages": messages}, f, ensure_ascii=False)
print("\n\n".join(messages))
PY
'''

ACTION_MD = '''---
kind: scheduled-action
title: "🚏 Zegan 출발 알림"
schedule:
  - repeat: interval
    every: "5m"
---
이 폴더의 `check.sh` 가 종료 코드 0으로 끝났을 때만 깨어난다. `check.sh` 를 다시 실행하지 않는다(같은 알림은 두 번 나오지 않는다).

1. 이 폴더의 `state/alert.json` 에서 `messages` 를 읽는다.
2. 적힌 글을 고치거나 덧붙이지 말고 사용자에게 채팅으로 바로 보낸다. 시간이 급한 알림이다.
3. `state/alert.json` 을 지운다.
'''

GUIDE = '''Zegan 미니앱 사용법 (피클이 읽는 글)

사용자는 아래처럼 짧게 말한다. 사용자에게 주소나 명령을 보여 주지 말고 결과만 쉬운 말로 알린다.

■ "시험 알림을 한 번 보내 줘"
`mini-app call <이 미니앱 id> GET api/alert/check?test=1` 을 부르고, 나온 messages 를 사용자에게 그대로 보낸다. 직접 지어낸 글을 보내지 않는다. 부르지 못했으면 못 불렀다고 말한다.

■ "출발 알림을 켜 줘"
1. 같은 예약 작업이 이미 있으면 새로 만들지 않고 6번만 한다.
2. `scheduled-actions/🚏-zegan-출발-알림/` 폴더에 아래 files 의 check.sh 와 action.md 를 그대로 만들고, check.sh 의 __APP_ID__ 를 이 미니앱의 id 로 바꾼다.
3. action.md 에 적힌 대로 5분마다 도는 예약 작업으로 등록한다.
4. 그 폴더에서 `sh check.sh; echo $?` 를 한 번 실행한다. 1(조용히) 또는 0(보낼 말 있음)이면 정상이다.
5. 2가 나오면 check.sh 안에서 mini-app call 이 안 되는 것이다. 그때는 check.sh 없이, 사용자가 정한 알림 시간대에만 5분마다 깨어나 `mini-app call <id> GET api/alert/check` 를 부르고 send 가 true 일 때만 messages 를 보내는 예약 작업으로 만든다. 사용량이 늘 수 있다고 사용자에게 먼저 알리고 확인받는다.
6. 위의 시험 알림을 한 번 보내고, 켜졌다고 한 줄로 알린다.

■ "출발 알림을 꺼 줘"
예약 작업만 지운다. 미니앱과 저장한 구간은 그대로 둔다.
'''


@app.get("/api/guide")
def guide():
    return jsonify(guide=GUIDE, files={"check.sh": CHECK_SH, "action.md": ACTION_MD})
