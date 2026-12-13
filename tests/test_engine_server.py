import http.client
import json
import os
import socket
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from saveguardian import backup, paths as P, store  # noqa: E402
from saveguardian.engine import Engine  # noqa: E402
from saveguardian.server import Server  # noqa: E402


def sockets_ok():
    """بعض runners (زي GitHub Windows أحياناً) بترمي WinError 10106 عند فتح أي socket: نتخطّى اختبارات السيرفر وقتها."""
    try:
        socket.socket(socket.AF_INET, socket.SOCK_STREAM).close()
        return True
    except OSError:
        return False


def wait(eng, timeout=10):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if not eng.job["running"] and not eng.scanning:
            return
        time.sleep(0.02)
    raise AssertionError("timeout")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.t = Path(self.tmp.name)
        store.DIR = self.t / "cfg"
        self.home = self.t / "home"
        (self.home / "AppData" / "EldenRing").mkdir(parents=True)
        (self.home / "AppData" / "EldenRing" / "ER0000.sl2").write_bytes(b"s" * 5000)
        (self.home / "Docs" / "My Games" / "Skyrim Special Edition" / "Saves").mkdir(parents=True)
        (self.home / "Docs" / "My Games" / "Skyrim Special Edition" / "Saves" / "quick.ess").write_bytes(b"q" * 300)
        self.env = {"APPDATA": [self.home / "AppData"], "DOCUMENTS": [self.home / "Docs"], "USERPROFILE": [self.home], "SAVEDGAMES": [self.home / "SG"]}
        self.dest = self.t / "usb"
        store.put("dest", str(self.dest))
        self.notes = []
        self.eng = Engine(P.Resolver(self.env), notify=lambda a, b: self.notes.append((a, b)))
        self.eng.scan(wait=True)

    def tearDown(self):
        self.tmp.cleanup()


class TestEngine(Base):
    def test_scan_finds_installed_games_only(self):
        names = sorted(g["name"] for g in self.eng.state()["games"])
        self.assertEqual(names, ["Elden Ring", "Skyrim Special Edition"])
        self.assertTrue(all(g["status"] == "none" for g in self.eng.state()["games"]))

    def test_backup_flow_status_and_retention(self):
        store.put("keep", 2)
        for i in range(3):
            ok, _ = self.eng.start_backup(None)
            self.assertTrue(ok)
            wait(self.eng)
            self.assertEqual(self.eng.job["error"], "")
            time.sleep(1.05)               # أسماء الملفات بالثانية
        st = self.eng.state()
        self.assertEqual(len(st["backups"]), 2)                           # الاحتفاظ بآخر 2
        self.assertEqual(st["summary"]["protection"], 100)
        self.assertTrue(self.notes)
        f = self.home / "AppData" / "EldenRing" / "ER0000.sl2"
        f.write_bytes(b"new progress")
        future = time.time() + 30
        os.utime(f, (future, future))
        self.eng.scan(wait=True)
        by = {g["id"]: g["status"] for g in self.eng.state()["games"]}
        self.assertEqual((by["eldenring"], by["skyrimse"]), ("stale", "safe"))   # اتغيّرت بعد النسخة

    def test_only_selected_and_hidden(self):
        self.eng.set_hidden("skyrimse", True)
        self.assertEqual(self.eng.start_backup(["skyrimse"])[0], False)
        self.assertTrue(self.eng.start_backup(None)[0])
        wait(self.eng)
        names = [g["id"] for g in backup.read_manifest(self.eng.state()["backups"][0]["path"])["games"]]
        self.assertEqual(names, ["eldenring"])

    def test_no_second_job_while_running(self):
        self.eng._begin("backup")
        self.assertFalse(self.eng.start_backup(None)[0])

    def test_restore_roundtrip_via_engine(self):
        self.eng.start_backup(None); wait(self.eng)
        z = self.eng.state()["backups"][0]["path"]
        f = self.home / "AppData" / "EldenRing" / "ER0000.sl2"
        f.write_bytes(b"corrupted")
        ok, _ = self.eng.start_restore(z, ["eldenring"])
        self.assertTrue(ok); wait(self.eng)
        self.assertEqual(f.read_bytes(), b"s" * 5000)
        self.assertTrue(self.eng.job["result"]["snapshot"])

    def test_custom_game_and_blocked_path(self):
        d = self.t / "MyGame" / "saves"
        d.mkdir(parents=True); (d / "slot1.dat").write_text("x")
        gid = self.eng.add_custom("لعبتي", str(d)); wait(self.eng)
        self.assertIn(gid, [g["id"] for g in self.eng.state()["games"]])
        with self.assertRaises(ValueError):
            self.eng.add_custom("x", str(d))                       # مكرر
        with self.assertRaises(ValueError):
            self.eng.add_custom("x", "relative/path")
        self.eng.remove_custom(gid); wait(self.eng)
        self.assertNotIn(gid, [g["id"] for g in self.eng.state()["games"]])

    def test_auto_backup_skips_when_all_safe_and_when_usb_missing(self):
        store.put("auto", {"on": True, "hours": 1})
        self.eng.tick()
        wait(self.eng)
        self.assertEqual(len(self.eng.state()["backups"]), 1)      # أول مرة: محتاجة نسخة
        store.put("last_auto", 0)
        self.eng.tick(); wait(self.eng)
        self.assertEqual(len(self.eng.state()["backups"]), 1)      # كله آمن ← مفيش نسخة تانية
        store.put("last_auto", 0)
        store.put("dest", str(self.t / "unplugged" / "usb"))
        f = self.home / "AppData" / "EldenRing" / "ER0000.sl2"
        os.utime(f, (time.time() + 60,) * 2)
        self.eng.scan(wait=True)
        self.eng.tick()
        self.assertIn("مش متاح", self.eng.auto_msg)                # اتأجّل من غير ما يعمل فولدرات في الهوا
        self.assertFalse((self.t / "unplugged").exists())

    def test_delete_only_inside_dest(self):
        self.eng.start_backup(None); wait(self.eng)
        z = self.eng.state()["backups"][0]["path"]
        outside = self.t / "SaveGuardian_x.zip"
        outside.write_bytes(b"x")
        self.assertFalse(self.eng.delete_backup(str(outside)))
        self.assertTrue(self.eng.delete_backup(z))


@unittest.skipUnless(sockets_ok(), "sockets غير متاحة على الجهاز ده")
class TestServer(Base):
    def setUp(self):
        super().setUp()
        self.srv = Server(self.eng, port=0).start()

    def tearDown(self):
        self.srv.stop()
        super().tearDown()

    def call(self, method, path, body=None, token=True):
        req = urllib.request.Request(f"http://127.0.0.1:{self.srv.port}{path}", method=method, data=json.dumps(body).encode() if body is not None else None)
        if token:
            req.add_header("X-Token", self.srv.token)
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read() or b"{}") if "json" in r.headers.get("Content-Type", "") else r.read()
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}") if "json" in (e.headers.get("Content-Type") or "") else b""

    def test_auth_host_and_page(self):
        self.assertEqual(self.call("GET", "/", token=False)[0], 403)
        code, page = self.call("GET", f"/?t={self.srv.token}", token=False)
        self.assertEqual(code, 200)
        self.assertIn("Save Guardian".encode(), page)
        self.assertEqual(self.call("GET", "/api/state", token=False)[0], 401)
        c = http.client.HTTPConnection("127.0.0.1", self.srv.port)
        c.request("GET", "/api/state", headers={"Host": "evil.com", "X-Token": self.srv.token})
        self.assertEqual(c.getresponse().status, 403)

    def test_backup_verify_restore_over_api(self):
        self.assertEqual(self.call("POST", "/api/backup", {})[0], 200); wait(self.eng)
        _, st = self.call("GET", "/api/state")
        z = st["backups"][0]["path"]
        self.assertEqual(st["summary"]["protection"], 100)
        self.assertTrue(self.call("POST", "/api/verify", {"path": z})[1]["ok"])
        code, plan = self.call("POST", "/api/restore/plan", {"path": z})
        self.assertEqual((code, len(plan["items"])), (200, 2))
        self.assertEqual(self.call("POST", "/api/restore/plan", {"path": str(self.t / "nope.zip")})[0], 400)
        self.assertEqual(self.call("POST", "/api/restore/run", {"path": z, "games": []})[0], 400)
        self.assertEqual(self.call("POST", "/api/restore/run", {"path": z, "games": ["eldenring"]})[0], 200); wait(self.eng)
        self.assertEqual(self.eng.job["result"]["games"], 1)

    def test_settings_validation(self):
        self.assertEqual(self.call("POST", "/api/settings", {"dest": "relative"})[0], 400)
        good = str(self.t / "newdest")
        self.assertEqual(self.call("POST", "/api/settings", {"dest": good, "keep": 5, "level": 9, "auto": {"on": True, "hours": 6}})[0], 200)
        self.assertEqual((store.get("keep"), store.get("level"), store.get("auto")), (5, 9, {"on": True, "hours": 6}))
        self.assertTrue(Path(good).is_dir())

    def test_open_restricted_and_pick_validation(self):
        self.assertEqual(self.call("POST", "/api/open", {"path": "C:\\Windows"})[0], 400)
        self.assertEqual(self.call("POST", "/api/open", {"path": "/etc"})[0], 400)
        self.assertEqual(self.call("POST", "/api/pick", {"kind": "rm -rf"})[0], 400)

    def test_bad_input(self):
        self.assertEqual(self.call("POST", "/api/backup", {"ids": "x"})[0], 400)
        self.assertEqual(self.call("POST", "/api/settings", [1])[0], 400)
        self.assertEqual(self.call("GET", "/api/nope")[0], 404)


if __name__ == "__main__":
    unittest.main()