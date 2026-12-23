"""Zegan 스토어판 백엔드.

하는 일은 하나다: 피클에 내장된 지도 조회 명령 `maps` 로 장소, 대중교통 길, 도착 정보를 물어보고 돌려준다.

- 저장하지 않는다. 파일, 데이터베이스, 환경 변수를 쓰지 않는다. 구간은 화면의 localStorage 에만 있다.
- 인터넷에 직접 접속하지 않는다.
- 앱이 열릴 때 피클이 부르는 api/load 에 바로 답한다. 조회가 안 되거나 값이 이상해도 오류 상태가 아니라 error 칸으로 알린다.
- 실행하는 명령은 `maps` 하나이고, 할 수 있는 일은 COMMANDS 의 네 가지뿐이다. 셸을 거치지 않는다.
"""
import hashlib
import json
import re
import subprocess
from datetime import datetime

from flask import Flask, jsonify, request

app = Flask(__name__)

COMMANDS = {"places", "geocode", "directions", "arrivals"}
LINES = {
    "1001": "1호선", "1002": "2호선", "1003": "3호선", "1004": "4호선", "1005": "5호선", "1006": "6호선",
    "1007": "7호선", "1008": "8호선", "1009": "9호선", "1032": "GTX-A", "1063": "경의중앙선", "1065": "공항철도",
    "1067": "경춘선", "1075": "수인분당선", "1077": "신분당선", "1081": "경강선", "1092": "우이신설선", "1093": "서해선", "1094": "신림선",
}


class LookupFailed(Exception):
    pass


def maps(command, *args, timeout=8):
    """피클 내장 지도 조회. 이 앱이 실행하는 유일한 명령이다."""
    if command not in COMMANDS:
        raise LookupFailed("not_allowed")
    try:
        done = subprocess.run(["maps", command, *args, "--country", "KR"], capture_output=True, text=True, timeout=timeout)
        reply = json.loads(done.stdout)
    except subprocess.TimeoutExpired:
        raise LookupFailed("timeout")
    except (OSError, ValueError):
        raise LookupFailed("unavailable")
    if not isinstance(reply, dict) or reply.get("ok") is not True or not isinstance(reply.get("data"), dict):
        raise LookupFailed(text(reply.get("code"), 40) if isinstance(reply, dict) else "unavailable")
    return reply["data"]


# ── 값 다듬기 ──
def text(value, size=60):
    return re.sub(r"\s+", " ", str(value if value is not None else "")).strip()[:size]


def number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) and value == value else None


def items(value):
    return [x for x in value if isinstance(x, dict)] if isinstance(value, list) else []


def word(name, size):
    """사용자가 적은 말. 명령의 옵션으로 읽히지 않게 '-' 로 시작하는 것은 받지 않는다."""
    value = text(request.args.get(name), size)
    return value if len(value) >= 2 and not value.startswith("-") else ""


def point(name):
    m = re.fullmatch(r"(\d{2}\.\d{1,8}),(\d{3}\.\d{1,8})", request.args.get(name, ""))
    return m[0] if m and 33 <= float(m[1]) <= 39 and 124 <= float(m[2]) <= 132 else ""


def place_of(p, fallback=""):
    lat, lon = number(p.get("latitude")), number(p.get("longitude"))
    if lat is None or lon is None or not (33 <= lat <= 39 and 124 <= lon <= 132):
        return None
    return {"name": text(p.get("name")) or text(p.get("address")) or fallback, "address": text(p.get("address"), 80), "lat": round(lat, 6), "lon": round(lon, 6)}


# ── 화면이 부르는 주소 (모두 보기만 한다) ──
@app.get("/api/load")
@app.get("/api/health")
def load():
    """미니앱을 열 때 피클이 먼저 부른다(화면의 window.initialData). 개인 정보도, 지도 조회도 없다."""
    return jsonify(ok=True, app="Zegan", lookups=sorted(COMMANDS))


@app.get("/api/me")
def me():
    """저장 칸을 사람마다 나누는 데 쓰는 짧은 표시. 피클이 붙여 주는 값을 되돌릴 수 없게 바꾼 것이고, 여기에 남기지 않는다."""
    uid = (request.headers.get("X-User") or "").strip()
    return jsonify(me=hashlib.sha256(("zegan:" + uid).encode()).hexdigest()[:16] if uid else "")


@app.get("/api/place")
def place():
    q = word("q", 80)
    if not q:
        return jsonify(error="bad_query")
    found = []
    try:
        found = [x for x in (place_of(p, q) for p in items(maps("places", q, "--limit", "4", timeout=4.5).get("places"))) if x]
    except LookupFailed:
        pass
    if not found:                       # 도로명 주소처럼 장소 이름이 아닌 것
        try:
            one = place_of(maps("geocode", q, timeout=4), q)
        except LookupFailed as e:
            if str(e) not in ("not_found", "invalid_input"):
                raise
            one = None
        found = [one] if one else []
    return jsonify(places=found[:4])


@app.get("/api/station")
def station():
    """길찾기가 영어로 준 역 이름을 한글로 바꾼다. 예: Sadang Station → 사당"""
    q = word("name", 60)
    if not q:
        return jsonify(error="bad_query")
    ask = q if re.search(r"station$", q, re.I) else q + " Station"
    for p in items(maps("places", ask, "--limit", "3", timeout=5).get("places")):
        name = text(p.get("name")).split(" ")[0]
        if re.search(r"지하철|전철", text(p.get("category"))) and re.fullmatch(r"[가-힣0-9().·]+역", name):
            return jsonify(name=name[:-1])
    return jsonify(name="")


@app.get("/api/route")
def route():
    start, end = point("from"), point("to")
    if not start or not end:
        return jsonify(error="bad_point")
    data = maps("directions", "--from", start, "--to", end, "--mode", "transit")
    return jsonify(routes=[r for r in map(route_of, items(data.get("routes"))[:6]) if r])


def minutes_between(start, end):
    try:
        return max(1, round((datetime.strptime(end, "%Y-%m-%d %H:%M") - datetime.strptime(start, "%Y-%m-%d %H:%M")).total_seconds() / 60))
    except ValueError:
        return None


def route_of(r):
    legs = []
    for s in items(r.get("steps")):
        mins = round(number(s.get("minutes")) or 0)
        if s.get("kind") == "transit":
            train = text(s.get("vehicle")).lower() != "bus"
            legs.append({"kind": "T" if train else "B", "min": mins, "line": text(s.get("line_short") or s.get("line"), 20), "way": re.sub(r"\s*방면$", "", text(s.get("headsign"), 40)),
                         "from": text(s.get("from_stop")), "to": text(s.get("to_stop")), "dep": text(s.get("departure"), 5), "arr": text(s.get("arrival"), 5), "stops": round(number(s.get("stops")) or 0)})
        elif s.get("kind") == "walk":
            if legs and legs[-1]["kind"] == "W":
                legs[-1]["min"] += mins
            else:
                legs.append({"kind": "W", "min": mins})
    legs = [x for x in legs if x["kind"] != "W" or x["min"] > 0]
    if not any(x["kind"] != "W" for x in legs):
        return None
    leave, arrive = text(r.get("departure"), 16), text(r.get("arrival"), 16)
    total = minutes_between(leave, arrive) or round(number(r.get("duration_minutes")) or 0)
    return {"leave": leave, "arrive": arrive, "total": total, "legs": legs}


@app.get("/api/arrivals")
def arrivals():
    mode, at = request.args.get("mode"), word("at", 60)
    if mode not in ("subway", "bus") or not at:
        return jsonify(error="bad_query")
    data = maps("arrivals", "--at", at, "--mode", mode)
    if data.get("availability") == "unavailable":
        raise LookupFailed(text(data.get("reason"), 40) or "unavailable")
    rows = []
    for g in items(data.get("groups")):
        for a in items(g.get("arrivals")):
            row = train_row(g, a, data.get("fetched_at")) if mode == "subway" else bus_row(g, a)
            if row:
                rows.append(row)
    return jsonify(rows=rows)


def age_seconds(seen, fetched):
    try:
        return (datetime.fromisoformat(fetched) - datetime.fromisoformat(seen)).total_seconds()
    except (TypeError, ValueError):
        return 0


def train_row(g, a, fetched):
    line, dest, msg = LINES.get(text(g.get("line_id")), ""), text(a.get("destination")), text(a.get("message"))
    if not line or not dest:
        return None
    sec, nth = number(a.get("remaining_seconds")), re.search(r"\[(\d+)\]번째 전역", msg)
    if nth:
        away = int(nth[1])
    elif msg.startswith("전역"):
        away = 1
    elif re.search(r"(도착|진입)$", msg):
        away = 0
    elif sec:
        away = max(1, round(sec / 120))
    else:
        return None                     # 이미 떠난 차
    if away == 0 and age_seconds(a.get("observed_at"), fetched) > 90:
        return None                     # 오래된 '도착'은 지금 서 있는 차가 아니다
    return {"line": line, "way": dest, "dir": text(g.get("direction"), 10), "away": away, "sec": round(sec) if sec else None}


def bus_row(g, a):
    line, msg = text(g.get("line"), 20), text(a.get("message"))
    if not line or re.search(r"운행종료|출발대기|회차대기|정보 ?없음", msg):
        return None
    sec, away = number(a.get("reported_seconds")), number(a.get("stops_away"))
    if sec is None and away is None:
        return None
    return {"line": line, "way": text(g.get("direction"), 30), "dir": "", "away": None if away is None else round(away), "sec": None if sec is None else round(sec)}


@app.errorhandler(LookupFailed)
def lookup_failed(e):
    return jsonify(error="lookup", reason=str(e))
