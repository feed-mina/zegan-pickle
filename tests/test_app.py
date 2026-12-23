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

    def check(self, now, rows=(), mode="real"):
        with mock.patch.object(z.time, "time", return_value=now), mock.patch.object(z, "call_server", return_value={"rows": list(rows), "mode": mode}) as m:
            r = self.req("GET", "alert/check").get_json()
            r["calls"] = m.call_count
            return r

    def test_date_helper(self):
        self.assertEqual((z.weekday(AT("00:10")), z.hm(AT("13:30"))), (3, "13:30"))

    def test_leave_alert_once_from_ten_minutes_before(self):
        self.assertEqual(self.req("POST", "alerts", json={"plans": [LEAVE]}).status_code, 200)
        self.assertFalse(self.check(AT("12:05"))["send"])          # 13:30 - 69분 - 5분 = 12:16
        hit = self.check(AT("12:10"))
        self.assertIn("6분 뒤 나가야 해요", hit["messages"][0])
        self.assertIn("늦어도 12:16", hit["messages"][0])
        self.assertFalse(self.check(AT("12:15"))["send"])          # 같은 알림은 한 번만
        self.assertTrue(self.check(AT("12:10", 30))["send"])       # 다음 주 수요일에는 다시
        self.assertFalse(self.check(AT("12:10", 24))["send"])      # 고르지 않은 요일

    def test_leave_every_five_minute_offset_catches(self):
        for off in range(5):
            self.req("POST", "alerts", json={"plans": [{**LEAVE, "id": f"o{off}"}]})
            n = sum(self.check(AT("11:50") + (off + 5 * i) * 60)["send"] for i in range(10))
            self.assertEqual(n, 1, off)

    def test_leave_across_midnight(self):
        self.req("POST", "alerts", json={"plans": [{**LEAVE, "target": "00:30", "total": 40, "days": [4]}]})
        self.assertTrue(self.check(AT("23:40"))["send"])           # 목요일 00:30 도착 → 수요일 23:45 출발

    def test_ride_alert_window_direction_and_limits(self):
        self.req("POST", "alerts", json={"plans": [RIDE]})
        self.assertEqual(self.check(AT("07:20"), [row()])["calls"], 0)      # 시간대 밖이면 서버도 부르지 않는다
        other = row(key="4호선|하행", toward="상록수방면", etaSec=400)
        self.assertFalse(self.check(AT("07:30"), [other, row(etaSec=1200)])["send"])
        hit = self.check(AT("07:35"), [other, row(etaSec=540)])
        self.assertEqual(len(hit["messages"]), 1)
        self.assertIn("4분 뒤 나가면 당고개행을 타요", hit["messages"][0])
        self.assertIn("9분 뒤 도착 · 4역 전", hit["messages"][0])
        self.assertFalse(self.check(AT("07:40"), [row(etaSec=310)])["send"])   # 같은 차
        sent = sum(self.check(AT("07:50") + i * 700, [row(etaSec=500)])["send"] for i in range(3))
        self.assertEqual(sent, 2)                                   # 하루 3번까지

    def test_ride_skips_gone_missing_and_mock(self):
        self.req("POST", "alerts", json={"plans": [RIDE]})
        self.assertFalse(self.check(AT("07:35"), [row(away=-1), row(etaSec=None), row(etaSec=200)])["send"])
        r = self.check(AT("07:35"), [row(etaSec=500)], "mock")
        self.assertEqual((r["send"], r["errors"]), (False, ["mock"]))

    def test_alight(self):
        now = AT("09:00")
        with mock.patch.object(z.time, "time", return_value=now):
            self.assertEqual(self.req("POST", "alight", json={"alight": {"key": "k", "at": now + 1200, "name": "사당", "ride": "4호선"}}).status_code, 200)
            self.assertEqual(self.req("POST", "alight", json={"alight": {"at": now + 5}}).status_code, 400)
        self.assertFalse(self.check(now + 300)["send"])
        self.assertIn("5분 뒤 내려요 · 사당", self.check(now + 900)["messages"][0])
        self.assertFalse(self.check(now + 1000)["send"])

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
        for words in ("시험 알림을 한 번 보내 줘", "출발 알림을 켜 줘", "출발 알림을 꺼 줘"):
            self.assertIn(words, guide)

    def test_check_script(self):
        """피클의 mini-app 명령을 흉내 내어 check.sh 의 종료 코드를 본다."""
        d = tempfile.mkdtemp()
        with open(d + "/check.sh", "w", encoding="utf-8") as f:
            f.write(self.req("GET", "guide").get_json()["files"]["check.sh"])
        def run(reply):
            with open(d + "/mini-app", "w", encoding="utf-8") as f:
                f.write("#!/bin/sh\ncat <<'X'\n" + reply + "\nX\n")
            os.chmod(d + "/mini-app", 0o755)
            return subprocess.run(["sh", "check.sh"], cwd=d, env={**os.environ, "PATH": d + ":" + os.environ["PATH"]}, capture_output=True, text=True)
        wrap = lambda b: '{"ok": true, "data": {"status": 200, "body": "' + b.replace('"', '\\"') + '"}}'  # noqa: E731
        hit = run(wrap('{"send": true, "messages": ["지금 나가요"]}'))
        self.assertEqual((hit.returncode, hit.stdout.strip()), (0, "지금 나가요"))
        self.assertTrue(os.path.exists(d + "/state/alert.json"))
        self.assertEqual(run(wrap('{"send": false, "messages": []}')).returncode, 1)
        self.assertEqual(run('{"send": false, "messages": []}').returncode, 1)
        self.assertEqual(run("error").returncode, 2)


if __name__ == "__main__":
    unittest.main()
