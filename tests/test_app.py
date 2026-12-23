"""알림 계산과 저장 시험. 바깥 서버는 부르지 않는다.  실행: python3 tests/test_app.py"""
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

os.environ["DATA_DIR"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "mini-app"))
import app as z  # noqa: E402

# 2026-12-23 은 수요일(3)
AT = lambda hhmm, day=23: z.day_start(1797998400 + (day - 23) * 86400) + z.minutes(hhmm) * 60  # noqa: E731
RIDE = {"id": "r1", "kind": "ride", "name": "출근", "type": "subway", "stop": "수원", "keys": [], "match": {"line": "4호선", "next": "금정"}, "walk": 5, "days": [1, 2, 3, 4, 5], "from": "07:30", "to": "08:30"}
LEAVE = {"id": "l1", "kind": "leave", "name": "약속", "target": "13:30", "total": 69, "days": [3]}
row = lambda **k: {"kind": "T", "key": "4호선|상행", "name": "당고개행", "line": "4호선", "updn": "상행", "toward": "금정방면", "etaSec": 600, "away": 4, **k}  # noqa: E731


class Case(unittest.TestCase):
    def setUp(self):
        self.user = "user-" + self.id()
        self.c = z.app.test_client()

    def req(self, method, path, **k):
        return self.c.open("/api/" + path, method=method, headers={"X-User": k.pop("user", self.user)}, **k)

    def due(self, now, pid):
        with mock.patch.object(z.time, "time", return_value=now):
            return self.req("GET", "alert/due?id=" + pid).get_json()

    def items(self, now=None):
        with mock.patch.object(z.time, "time", return_value=now or AT("09:00")):
            return self.req("GET", "guide").get_json()["items"]

    def test_date_helper(self):
        self.assertEqual((z.weekday(AT("00:10")), z.hm(AT("13:30"))), (3, "13:30"))

    def test_leave_is_reserved_at_a_fixed_time(self):
        self.req("POST", "alerts", json={"plans": [LEAVE]})
        it = self.items()[0]
        self.assertEqual((it["how"], it["days"], it["time"]), ("fixed", "수", "12:06"))      # 13:30 - 69분 - 5분 - 10분
        d = self.due(AT("12:06"), "l1")
        self.assertTrue(d["send"])
        self.assertIn("10분 뒤 나가야 해요", d["message"])
        self.assertIn("늦어도 12:16", d["message"])
        self.assertIn("지금 나가야 해요", self.due(AT("12:20"), "l1")["message"])             # 조금 늦게 깨어나도 보낸다
        self.assertFalse(self.due(AT("12:06", 24), "l1")["send"])
        self.assertFalse(self.due(AT("15:00"), "l1")["send"])
        self.req("POST", "alerts", json={"plans": []})
        self.assertFalse(self.due(AT("12:06"), "l1")["send"])                                # 화면에서 끈 알림은 보내지 않는다

    def test_leave_across_midnight(self):
        self.assertEqual(z.leave_schedule({**LEAVE, "target": "00:30", "total": 40, "days": [0, 4]}), ([3, 6], "23:35"))
        self.req("POST", "alerts", json={"plans": [{**LEAVE, "target": "00:30", "total": 40, "days": [4]}]})
        self.assertTrue(self.due(AT("23:35"), "l1")["send"])

    def test_synced_state(self):
        self.req("POST", "alerts", json={"plans": [LEAVE, RIDE]})
        self.req("POST", "alert/synced", json={"ids": ["l1", "nope"]})
        a = self.req("GET", "state").get_json()["alerts"]
        self.assertEqual([p["on"] for p in a["plans"]], [True, False])
        a = self.req("POST", "alerts", json={"plans": [{**RIDE, "on": True}]}).get_json()      # 화면이 켜짐을 속일 수 없다
        self.assertEqual((a["plans"][0]["on"], a["leftover"]), (False, 1))
        self.assertEqual(self.req("POST", "alert/synced", json={"ids": []}).get_json()["leftover"], 0)
        self.assertEqual(self.req("POST", "alert/synced", json={"ids": "l1"}).status_code, 400)

    def test_ride_rules(self):
        other = row(key="4호선|하행", toward="상록수방면", etaSec=400)
        self.assertIsNone(z.check_ride(RIDE, 0, [other, row(etaSec=1200)]))
        hit = z.check_ride(RIDE, 0, [other, row(etaSec=540)])
        self.assertIn("4분 뒤 나가면 당고개행을 타요", hit[2])
        self.assertIsNone(z.check_ride(RIDE, 0, [row(away=-1), row(etaSec=None), row(etaSec=200)]))
        self.assertTrue(z.ride_active(RIDE, AT("07:30")) and not z.ride_active(RIDE, AT("08:30")) and not z.ride_active(RIDE, AT("07:30", 26)))

    def test_ride_script_runs_alone(self):
        """피클에 넘기는 check.sh 를 진짜로 돌린다. 미니앱을 부르지 않고 도착 서버만 본다."""
        import http.server
        import json
        import threading
        t = time.gmtime(time.time() + z.KST)
        if t.tm_hour * 60 + t.tm_min > 1430:
            self.skipTest("자정 직전")
        reply = {"mode": "real", "rows": [row(etaSec=540), row(name="진접행", etaSec=400)]}
        calls = []

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                calls.append(self.path)
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(reply).encode())

            def log_message(self, *_a):
                pass

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        m = t.tm_hour * 60 + t.tm_min
        plan = {**RIDE, "days": list(range(7)), "from": f"{m // 60:02d}:{m % 60:02d}", "to": f"{(m + 8) // 60:02d}:{(m + 8) % 60:02d}", "name": "출근 '1'"}

        def run(p, d):
            with mock.patch.object(z, "SERVER", f"http://127.0.0.1:{srv.server_port}"):
                text = z.ride_script(z.clean_plan(p))
            self.assertNotIn("mini-app", text)
            with open(d + "/check.sh", "w", encoding="utf-8") as f:
                f.write(text)
            return subprocess.run(["sh", "check.sh"], cwd=d, env={**os.environ, "no_proxy": "127.0.0.1", "NO_PROXY": "127.0.0.1"}, capture_output=True, text=True)
        d = tempfile.mkdtemp()
        a = run(plan, d)
        self.assertEqual(a.returncode, 0, a.stderr)
        self.assertIn("진접행을 타요 · 출근 '1'", a.stdout)
        with open(d + "/state/alert.json", encoding="utf-8") as f:
            self.assertEqual(json.load(f)["message"], a.stdout.strip())
        self.assertEqual(run(plan, d).returncode, 1)                      # 같은 차는 다시 알리지 않는다
        reply["mode"] = "mock"
        self.assertEqual(run(plan, tempfile.mkdtemp()).returncode, 1)
        n = len(calls)
        off = {**plan, "days": [(z.weekday(time.time()) + 3) % 7]}
        self.assertEqual(run(off, tempfile.mkdtemp()).returncode, 1)
        self.assertEqual(len(calls), n)                                   # 시간대 밖에서는 서버도 부르지 않는다
        srv.shutdown()
        self.assertEqual(run(plan, tempfile.mkdtemp()).returncode, 2) if srv.server_close() is None else None

    def test_alight(self):
        now = AT("09:00")
        with mock.patch.object(z.time, "time", return_value=now):
            self.assertEqual(self.req("POST", "alight", json={"alight": {"key": "k", "at": now + 1200, "name": "사당", "ride": "4호선"}}).status_code, 200)
            self.assertEqual(self.req("POST", "alight", json={"alight": {"at": now + 300}}).status_code, 400)
        it = self.items(now)[0]
        self.assertEqual((it["id"], it["how"], it["time"]), ("alight", "once", "09:15"))
        self.assertIn("5분 뒤 내려요 · 사당 (4호선)", self.due(now + 900, "alight")["message"])
        with mock.patch.object(z.time, "time", return_value=now):
            self.assertTrue(self.req("POST", "alert/synced", json={"ids": ["alight"]}).get_json()["alight"]["on"])
            self.req("POST", "alight", json={"alight": None})
        self.assertFalse(self.due(now + 900, "alight")["send"])

    def test_bad_input(self):
        for p in ({**LEAVE, "target": "25:00"}, {**LEAVE, "days": []}, {**LEAVE, "days": [9]}, {**RIDE, "to": "07:30"}, {**RIDE, "to": "10:00"}, {**RIDE, "stop": "<b>"}, {**RIDE, "type": "gbus"}, {**LEAVE, "id": "A!"}, {**LEAVE, "total": "x"}, {}, None):
            self.assertEqual(self.req("POST", "alerts", json={"plans": [p]}).status_code, 400, p)
        self.assertEqual(self.req("POST", "alerts", json={"plans": [{**LEAVE, "id": f"p{i}"} for i in range(5)]}).status_code, 400)
        self.assertEqual(self.req("POST", "state", json={"favs": "x"}).status_code, 400)

    def test_users_are_separate(self):
        self.req("POST", "state", json={"trip": {"name": "집"}, "favs": []})
        self.assertEqual(self.req("GET", "state").get_json()["store"]["trip"], {"name": "집"})
        self.assertIsNone(self.req("GET", "state", user="someone").get_json()["store"]["trip"])

    def test_only_reads_from_own_server(self):
        self.assertTrue(z.SERVER.startswith("https://zegan-pickle."))
        with mock.patch.object(z, "call_server", return_value={"rows": []}) as m:
            self.assertEqual(self.req("GET", "live/arrivals?type=subway&station=x&evil=1").status_code, 200)
            m.assert_called_once_with("arrivals", {"type": "subway", "station": "x"})
            for path in ("live/alert", "live/auth", "pet/now", "pet/music"):
                self.assertEqual(self.req("GET", path).status_code, 404)
        with mock.patch.object(z, "call_server", side_effect=z.ServerError("quota", "daily_subway")):
            r = self.req("GET", "live/arrivals")
            self.assertEqual((r.status_code, r.get_json()["error"]), (502, "quota"))
        with mock.patch.object(z.urllib.request, "urlopen", side_effect=OSError):
            self.assertEqual(self.req("GET", "live/health").get_json()["error"], "unreachable")

    def test_messages_to_pickle_are_plain_words(self):
        """피클에게 보내는 글은 사용자 눈에 그대로 보인다. 주소·영어 명령이 섞이지 않게 한다."""
        with open(os.path.join(os.path.dirname(z.__file__), "index.html"), encoding="utf-8") as f:
            found = re.findall(r'href="prompt:([^"]*)"', f.read())
        self.assertGreaterEqual(len(found), 3)
        for text in found:
            self.assertLessEqual(len(text), 60, text)
            self.assertEqual(re.sub(r"Zegan|[가-힣 .]", "", text), "", text)
        guide = self.req("GET", "guide").get_json()["guide"]
        for words in ("시험 알림을 한 번 보내 줘", "알림을 맞춰 줘", "내릴 때 알림을 맞춰 줘", "출발 알림을 꺼 줘"):
            self.assertIn(words, guide)

    def test_places(self):
        home = {"label": "집", "name": "서울 중구 세종대로 110", "lon": 126.978, "lat": 37.5665}
        self.assertEqual(self.req("POST", "places", json={"places": [home, {**home, "label": "회사", "extra": 1}]}).status_code, 200)
        self.req("POST", "state", json={"trip": None, "favs": []})                # 구간을 저장해도 자주 쓰는 곳은 그대로
        got = self.req("GET", "state").get_json()["places"]
        self.assertEqual([p["label"] for p in got], ["집", "회사"])
        self.assertNotIn("extra", got[1])
        self.assertEqual(self.req("GET", "state", user="someone").get_json()["places"], [])
        for p in ([home, home], [{**home, "label": " "}], [{**home, "lon": 0}], [{**home, "lat": "37"}], ["x"], "x", [{**home, "label": str(i)} for i in range(9)]):
            self.assertEqual(self.req("POST", "places", json={"places": p}).status_code, 400, p)
        self.assertEqual(self.req("POST", "places", json={"places": []}).get_json()["places"], [])

    def test_here_is_read_once_and_expires(self):
        now = 1_800_000_000
        with mock.patch.object(z.time, "time", return_value=now):
            self.assertIsNone(self.req("GET", "here").get_json()["place"])
            self.assertEqual(self.req("POST", "here", json={"lon": 126.73, "lat": 37.34}).status_code, 200)
            self.assertIsNone(self.req("GET", "here", user="someone").get_json()["place"])
            self.assertEqual(self.req("GET", "here").get_json()["place"], {"lon": 126.73, "lat": 37.34})
            self.assertIsNone(self.req("GET", "here").get_json()["place"])
            for p in ({"lon": 37.34, "lat": 126.73}, {"lon": "126", "lat": 37}, {}, {"lon": True, "lat": 37}):
                self.assertEqual(self.req("POST", "here", json=p).status_code, 400, p)
            self.req("POST", "here", json={"lon": 126.73, "lat": 37.34})
        with mock.patch.object(z.time, "time", return_value=now + 301):
            self.assertIsNone(self.req("GET", "here").get_json()["place"])


if __name__ == "__main__":
    unittest.main()
