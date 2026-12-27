"""스토어판 시험. 진짜 maps 는 부르지 않는다.  실행: python3 test_store.py"""
import ast
import json
import os
import re
import subprocess
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import app as z  # noqa: E402

SUBWAY = {"availability": "available", "fetched_at": "2026-12-23T05:16:33+00:00", "groups": [
    {"line_id": "1004", "direction": "상행", "arrivals": [{"destination": "불암산", "message": "오이도 도착", "remaining_seconds": None, "observed_at": "2026-12-23T14:15:28+09:00"}]},
    {"line_id": "1004", "direction": "하행", "arrivals": [{"destination": "오이도", "message": "오이도 도착", "remaining_seconds": None, "observed_at": "2026-12-23T14:01:00+09:00"}, {"destination": "오이도", "message": "오이도 출발", "remaining_seconds": None}]},
    {"line_id": "1075", "direction": "상행", "arrivals": [{"destination": "청량리", "message": "[12]번째 전역 (신포)", "remaining_seconds": None}, {"destination": "왕십리", "message": "전역 출발", "remaining_seconds": 90}]}]}
ROUTE = {"routes": [{"departure": "2026-12-23 23:42", "arrival": "2026-12-24 01:11", "duration_minutes": 116, "steps": [
    {"kind": "walk", "minutes": 3}, {"kind": "transit", "vehicle": "bus", "line": "경기 일반버스", "line_short": "99-3", "headsign": "오이도역", "from_stop": "A", "departure": "23:44", "to_stop": "B", "arrival": "00:03", "stops": 14, "minutes": 19},
    {"kind": "walk", "minutes": 1}, {"kind": "walk", "minutes": 0}, {"kind": "transit", "vehicle": "subway", "line_short": "4호선", "headsign": "불암산역 방면", "from_stop": "Oido", "departure": "00:08", "to_stop": "Sadang Station", "arrival": "01:10", "stops": 23, "minutes": 62}]}, {"steps": [{"kind": "walk", "minutes": 9}]}]}


class Case(unittest.TestCase):
    def ask(self, path, data=None, raw=None, error=None):
        done = subprocess.CompletedProcess([], 0, raw if raw is not None else json.dumps({"ok": True, "data": data}), "")
        with mock.patch.object(z.subprocess, "run", side_effect=error, return_value=done) as run:
            r = z.app.test_client().get(path)
            return r.status_code, r.get_json(), run

    def test_subway(self):
        code, got, run = self.ask("/api/arrivals?mode=subway&at=오이도역", SUBWAY)
        self.assertEqual([(r["line"], r["way"], r["away"], r["sec"]) for r in got["rows"]], [("4호선", "불암산", 0, None), ("수인분당선", "청량리", 12, None), ("수인분당선", "왕십리", 1, 90)])
        self.assertEqual(run.call_args[0][0], ["maps", "arrivals", "--at", "오이도역", "--mode", "subway", "--country", "KR"])

    def test_route_across_midnight(self):
        _, got, run = self.ask("/api/route?from=37.36,126.73&to=37.47,126.98", ROUTE)
        self.assertEqual(len(got["routes"]), 1)
        r = got["routes"][0]
        self.assertEqual((r["total"], [x["kind"] for x in r["legs"]], r["legs"][3]["way"]), (89, ["W", "B", "W", "T"], "불암산역"))
        self.assertIn("directions", run.call_args[0][0])

    def test_failures_are_plain_errors(self):
        for kw in ({"error": subprocess.TimeoutExpired("maps", 8)}, {"error": FileNotFoundError()}, {"raw": "oops"}, {"raw": '{"ok": false, "code": "x"}'}, {"raw": "[]"}, {"data": {"availability": "unavailable", "reason": "timeout"}}):
            code, got, _ = self.ask("/api/arrivals?mode=bus&at=오이도역", **kw)
            self.assertEqual((code, got["error"]), (200, "lookup"), kw)

    def test_bus_stop_name(self):
        """피클이 실제로 준 답(2026-12-27)의 모양. 이름이 비슷한 세무서가 아니라 정류장 이름을 고른다."""
        stop = {"name": "강남역.역삼세무서", "latitude": 37.498243, "longitude": 127.029334, "address": "대한민국 서울특별시", "hours": [], "phone": None, "website": None}
        office = {"name": "서초세무서", "latitude": 37.498211, "longitude": 127.030050, "address": "서울특별시 강남구 테헤란로 114", "hours": ["월요일: 오전 9:00 ~ 오후 6:00"], "phone": "+82 2-000-0000", "website": None}
        path = "/api/stop?name=Gangnam Station. Yeoksam District Tax Office&near=37.4979,127.0276&within=600"
        _, got, run = self.ask(path, {"places": [office, stop]})
        self.assertEqual(got["name"], "강남역.역삼세무서")
        self.assertEqual(run.call_args[0][0], ["maps", "places", "Gangnam Station. Yeoksam District Tax Office", "--language", "ko", "--limit", "3", "--country", "KR"])
        self.assertEqual(self.ask(path, {"places": [office]})[1]["name"], "")                                        # 가게·관공서
        self.assertEqual(self.ask(path, {"places": [{**stop, "latitude": 37.6}]})[1]["name"], "")                    # 자리가 멀다
        self.assertEqual(self.ask(path, {"places": [{**stop, "name": "강남역"}]})[1]["name"], "")                    # 이름 토막이 다르다
        self.assertEqual(self.ask(path, {"places": [{**stop, "name": "Gangnam. Station"}]})[1]["name"], "")          # 한글이 아니다
        self.assertEqual((z.parts("Hongik Univ. Station"), z.parts("홍대입구역")), (1, 1))

    def test_first_stop_name_comes_with_the_route(self):
        walk, bus = {"kind": "walk", "minutes": 4}, {"kind": "transit", "vehicle": "bus", "line": "서울 간선버스", "line_short": "740", "headsign": "삼성역", "from_stop": "Donggyo-dong Samgeori", "departure": "19:13", "to_stop": "Gangnam Station. Yeoksam District Tax Office", "arrival": "19:48", "stops": 26, "distance_m": 13332, "minutes": 36}
        group = {"stop": {"id": "113000421", "name": "동교동삼거리", "latitude": 37.558067, "longitude": 126.928543, "source": "seoul_bus", "city_code": None}}
        one = {"departure": "2026-12-27 19:09", "arrival": "2026-12-27 19:50", "steps": [walk, bus]}
        names = lambda data, at="37.5572,126.9254": self.ask("/api/route?from=" + at + "&to=37.4979,127.0276", data)[1]["names"]  # noqa: E731
        want = {"Donggyo-dong Samgeori": "동교동삼거리"}
        self.assertEqual(names({"routes": [one], "first_boarding_arrivals": {"groups": [group]}}), want)
        self.assertEqual(names({"routes": [{**one, "first_boarding_arrivals": {"groups": [{**group, "line": "740"}]}}]}), want)
        self.assertEqual(names({"routes": [one], "first_boarding_arrivals": {"groups": [{**group, "line": "99"}]}}), {})      # 다른 노선
        self.assertEqual(names({"routes": [one], "first_boarding_arrivals": {"groups": [group]}}, "37.4979,127.0276"), {})  # 출발지에서 멀다
        self.assertEqual(names({"routes": [one]}), {})

    def test_bad_input_never_reaches_maps(self):
        for path in ("place?q=a", "place?q=--help", "station?name=-x", "stop?name=-x&near=37.4,126.9&within=500", "stop?name=Sadang&near=1,2&within=500", "stop?name=Sadang&near=37.4,126.9&within=x", "arrivals?mode=x&at=오이도역", "arrivals?mode=bus&at=--at", "route?from=1,2&to=37.4,126.9", "route?from=37.4,126.9;ls&to=37.4,126.9"):
            code, got, run = self.ask("/api/" + path, {})
            self.assertEqual((code, run.call_count, "error" in got), (200, 0, True), path)

    def test_load_answers_right_away(self):
        """피클은 미니앱을 열 때 api/load 를 먼저 부른다. 지도 조회가 전혀 안 되는 곳에서도 200 이어야 한다."""
        for path in ("load", "health"):
            code, got, run = self.ask("/api/" + path, error=FileNotFoundError())
            self.assertEqual((code, got["ok"], run.call_count), (200, True, 0))
        for rule in z.app.url_map.iter_rules():                 # 값 없이 불러도 어느 주소도 오류 상태를 내지 않는다
            if rule.rule.startswith("/api/"):
                self.assertEqual(self.ask(rule.rule, error=FileNotFoundError())[0], 200, rule.rule)

    def test_me_separates_people_without_leaking(self):
        c = z.app.test_client()
        a, b = (c.get("/api/me", headers={"X-User": u}).get_json()["me"] for u in ("kim-1234", "lee-5678"))
        self.assertRegex(a, r"^[0-9a-f]{16}$")
        self.assertNotEqual(a, b)
        self.assertNotIn("kim", a)
        self.assertEqual(c.get("/api/me").get_json()["me"], "")
        self.assertNotIn(a, c.get("/api/load", headers={"X-User": "kim-1234"}).get_data(as_text=True))      # load 는 누구에게나 같은 답

    def test_time_limit(self):
        """요청 하나는 10초 안에 끝나야 한다."""
        with mock.patch.object(z, "maps", side_effect=z.LookupFailed("timeout")) as m:
            z.app.test_client().get("/api/place?q=사당역")
            self.assertLess(sum(c.kwargs.get("timeout", 8) for c in m.call_args_list), 9)

    def test_store_rules(self):
        """반려됐던 이유가 다시 생기지 않게 한다."""
        files = {n: open(os.path.join(HERE, n), encoding="utf-8").read() for n in ("app.py", "app.js", "index.html", "style.css")}
        for name, text in files.items():
            self.assertLess(len(text.encode()), 40_000, name)
        tree = ast.parse(files["app.py"])
        used = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names} | {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        self.assertEqual(used, {"hashlib", "json", "math", "re", "subprocess", "datetime", "flask"})
        calls = [ast.unparse(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)]
        self.assertEqual(calls.count("subprocess.run"), 1)
        self.assertFalse({"open", "eval", "exec", "__import__", "compile"} & set(calls))
        self.assertNotIn("shell=", files["app.py"])
        for name in ("app.js", "index.html", "style.css"):
            urls = [u for u in re.findall(r"https?://[^\s'\"<>)]+", files[name]) if not u.startswith("http://www.w3.org/")]
            self.assertEqual(urls, [], name)
        links = re.findall(r'<a id="(\w+)" href="prompt:([^"]+)"', files["index.html"])
        self.assertEqual(len(links), files["index.html"].count("<a "))
        self.assertLessEqual(len(links), 100)                   # 피클은 한 페이지에서 앞의 100개만 연다
        self.assertEqual(len({x for _, x in links}), len(links))
        said = dict(links)
        self.assertEqual((said["in5"], said["in60"], said["in130"], said["in360"]), tuple(x + " 뒤에 나갈 시간이라고 알려 줘." for x in ("5분", "1시간", "2시간 10분", "6시간")))
        self.assertEqual((said["w0500"], said["w1440"]), ("평일마다 5시에 나갈 시간이라고 알려 줘.", "평일마다 14시 40분에 나갈 시간이라고 알려 줘."))


if __name__ == "__main__":
    unittest.main()
