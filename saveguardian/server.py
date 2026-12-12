"""سيرفر محلي (127.0.0.1 بس) بيقدم الواجهة والـ API للـ engine.

تصميم الأمان:
  • token عشوائي في كل تشغيل (بيتبعت في X-Token header، والصفحة بتستقبله من ?t=).
  • التحقق من الـ Host header عشان نمنع DNS rebinding.
  • مش بيسمع غير على 127.0.0.1 (لو غيره، مش هيشتغل من النت أصلاً).
  • CORS ممنوع (same-origin فقط).
  • مفيش تسجيل لأي محتوى حساس في الـ log.
"""
import json
import os
import secrets
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import autostart, backup, dialogs, store
from .logs import log, path as log_path

# في dev: <project>/docs/index.html
# في exe: <_MEIPASS>/docs/index.html
if getattr(sys, "frozen", False):
    ROOT = Path(sys._MEIPASS)  # noqa: SLF001 (PyInstaller)
else:
    ROOT = Path(__file__).resolve().parent.parent
UI_FILE = ROOT / "docs" / "index.html"

ALLOWED_HOSTS = {"127.0.0.1", "localhost"}
MAX_BODY = 1_000_000  # 1MB

# ============================================================
# Handler
# ============================================================
class Handler(BaseHTTPRequestHandler):
    server_version = "SaveGuardian"
    sys_version = ""
    protocol_version = "HTTP/1.1"

    # مفيش spam في الـ stderr
    def log_message(self, fmt, *args):
        pass

    # -------- helpers --------
    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        elif isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, code, obj):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"))

    def _err(self, code, msg):
        self._json(code, {"error": msg})

    def _host_ok(self):
        host = (self.headers.get("Host") or "").split(":", 1)[0].strip().lower()
        return host in ALLOWED_HOSTS

    def _token_ok(self):
        return secrets.compare_digest(self.headers.get("X-Token", ""), self.server.token)

    def _read_json(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except (TypeError, ValueError):
            return None
        if n <= 0 or n > MAX_BODY:
            return None
        try:
            return json.loads(self.rfile.read(n).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return None

    # -------- GET --------
    def do_GET(self):
        if not self._host_ok():
            return self._err(403, "Host غير مسموح")
        u = urlparse(self.path)
        if u.path == "/":
            tok = (parse_qs(u.query).get("t") or [""])[0]
            if not secrets.compare_digest(tok, self.server.token):
                return self._err(403, "افتح البرنامج من الأيقونة عشان تدخل")
            try:
                page = UI_FILE.read_bytes()
            except OSError as e:
                log.error("UI file missing: %s", e)
                return self._err(500, "الواجهة مش موجودة")
            return self._send(200, page, "text/html; charset=utf-8")
        if u.path.startswith("/api/"):
            if not self._token_ok():
                return self._err(401, "توكن غلط")
            return self._api_get(u)
        self._err(404, "مش موجود")

    def _api_get(self, u):
        eng = self.server.engine
        if u.path == "/api/state":
            st = eng.state()
            st["windows"] = os.name == "nt"
            st["autostart"] = autostart.is_enabled()
            rev = (parse_qs(u.query).get("rev") or [""])[0]
            if rev and rev == str(st["rev"]):
                return self._json(200, {"same": True})
            return self._json(200, st)
        if u.path == "/api/log":
            try:
                text = log_path().read_text(encoding="utf-8", errors="ignore")[-20_000:]
            except OSError:
                text = ""
            return self._json(200, {"text": text})
        self._err(404, "مش موجود")

    # -------- POST --------
    def do_POST(self):
        if not self._host_ok():
            return self._err(403, "Host غير مسموح")
        u = urlparse(self.path)
        if not u.path.startswith("/api/"):
            return self._err(404, "مش موجود")
        if not self._token_ok():
            return self._err(401, "توكن غلط")
        body = self._read_json()
        try:
            return self._api_post(u.path, body)
        except backup.BackupError as e:
            return self._err(400, str(e))
        except Exception as e:  # noqa: BLE001
            log.exception("api error on %s", u.path)
            return self._err(500, "خطأ: " + str(e)[:120])

    def _api_post(self, path, body):
        eng = self.server.engine
        B = body if isinstance(body, dict) else {}

        # ---------- backup ----------
        if path == "/api/backup":
            ids = B.get("ids", None)
            if ids is not None and not (isinstance(ids, list) and all(isinstance(x, str) for x in ids)):
                return self._err(400, "ids لازم يكون ليستة أسماء ألعاب")
            ok, msg = eng.start_backup(ids)
            if not ok:
                return self._err(400, msg)
            return self._json(200, {"ok": True})

        if path == "/api/cancel":
            eng.cancel.set()
            return self._json(200, {"ok": True})

        # ---------- verify ----------
        if path == "/api/verify":
            p = B.get("path")
            if not isinstance(p, str) or not p:
                return self._err(400, "path مطلوب")
            if not os.path.exists(p):
                return self._err(400, "الملف مش موجود")
            try:
                return self._json(200, backup.verify(p))
            except backup.BackupError as e:
                return self._json(200, {"ok": False, "error": str(e)})

        # ---------- restore ----------
        if path == "/api/restore/plan":
            p = B.get("path")
            if not isinstance(p, str) or not p:
                return self._err(400, "path مطلوب")
            if not os.path.exists(p):
                return self._err(400, "الملف مش موجود")
            return self._json(200, eng.plan_restore(p))

        if path == "/api/restore/run":
            p = B.get("path")
            games = B.get("games")
            allow_custom = bool(B.get("allow_custom"))
            if not isinstance(p, str) or not os.path.exists(p):
                return self._err(400, "الملف مش موجود")
            if not isinstance(games, list) or not games:
                return self._err(400, "اختار لعبة واحدة على الأقل")
            ok, msg = eng.start_restore(p, games, allow_custom=allow_custom)
            if not ok:
                return self._err(400, msg)
            return self._json(200, {"ok": True})

        # ---------- settings ----------
        if path == "/api/settings":
            if not isinstance(body, dict):
                return self._err(400, "الإعدادات لازم تكون object")
            return self._apply_settings(body)

        # ---------- open ----------
        if path == "/api/open":
            p = B.get("path")
            if not isinstance(p, str) or not p:
                return self._err(400, "path مطلوب")
            if not eng.allowed_open(p):
                return self._err(400, "المكان ده مش مسموح تفتحه")
            try:
                if os.name == "nt":
                    os.startfile(p)  # noqa: S606
                else:
                    import subprocess
                    subprocess.Popen(["xdg-open", p])
            except OSError as e:
                return self._err(500, str(e)[:80])
            return self._json(200, {"ok": True})

        # ---------- pick (نوافذ ويندوز الأصلية) ----------
        if path == "/api/pick":
            kind = B.get("kind")
            if kind not in ("folder", "file"):
                return self._err(400, "kind لازم folder أو file")
            result = dialogs.pick(kind)
            return self._json(200, {"path": result or ""})

        # ---------- scan ----------
        if path == "/api/scan":
            if not eng.scan():
                return self._err(400, "فيه مسح شغال دلوقتي")
            return self._json(200, {"ok": True})

        # ---------- hide / custom ----------
        if path == "/api/hide":
            gid = B.get("id")
            if not isinstance(gid, str) or not gid:
                return self._err(400, "id مطلوب")
            eng.set_hidden(gid, bool(B.get("hidden")))
            return self._json(200, {"ok": True})

        if path == "/api/custom/add":
            name, p = B.get("name"), B.get("path")
            if not isinstance(name, str) or not isinstance(p, str):
                return self._err(400, "الاسم والمسار مطلوبين")
            try:
                gid = eng.add_custom(name, p)
            except ValueError as e:
                return self._err(400, str(e))
            return self._json(200, {"id": gid})

        if path == "/api/custom/remove":
            gid = B.get("id")
            if not isinstance(gid, str) or not gid:
                return self._err(400, "id مطلوب")
            eng.remove_custom(gid)
            return self._json(200, {"ok": True})

        # ---------- delete backup ----------
        if path == "/api/backup/delete":
            p = B.get("path")
            if not isinstance(p, str) or not p:
                return self._err(400, "path مطلوب")
            if not eng.delete_backup(p):
                return self._err(400, "مش مسموح تحذف الملف ده")
            return self._json(200, {"ok": True})

        # ---------- autostart ----------
        if path == "/api/autostart":
            on = bool(B.get("on"))
            autostart.set_enabled(on)
            store.put("asked_autostart", True)  # عشان البانر مايظهرش تاني
            return self._json(200, {"ok": True, "autostart": autostart.is_enabled()})

        # ---------- quit ----------
        if path == "/api/quit":
            self.server.on_quit()
            return self._json(200, {"ok": True})

        return self._err(404, "مش موجود")

    # -------- settings validation --------
    def _apply_settings(self, B):
        if "dest" in B:
            d = B.get("dest")
            if not isinstance(d, str):
                return self._err(400, "dest لازم يكون نص")
            if d == "":
                store.put("dest", "")
            else:
                p = Path(d)
                if not p.is_absolute():
                    return self._err(400, "المسار لازم يكون مطلق (يبدأ بـ C:\\ مثلاً)")
                try:
                    p.mkdir(parents=True, exist_ok=True)
                except OSError as e:
                    return self._err(400, "مش قادر أعمل الفولدر: " + str(e)[:80])
                store.put("dest", str(p))
        if "keep" in B:
            try:
                keep = int(B["keep"])
            except (TypeError, ValueError):
                return self._err(400, "keep لازم يكون رقم")
            if not 1 <= keep <= 200:
                return self._err(400, "keep لازم يكون بين 1 و 200")
            store.put("keep", keep)
        if "level" in B:
            try:
                level = int(B["level"])
            except (TypeError, ValueError):
                return self._err(400, "level لازم يكون رقم")
            if level not in (1, 6, 9):
                return self._err(400, "level لازم 1 أو 6 أو 9")
            store.put("level", level)
        if "auto" in B:
            a = B["auto"]
            if not isinstance(a, dict) or not isinstance(a.get("on"), bool):
                return self._err(400, "auto لازم {on: bool, hours: int}")
            try:
                hours = int(a.get("hours", 24))
            except (TypeError, ValueError):
                return self._err(400, "auto.hours لازم رقم")
            if not 1 <= hours <= 24 * 30:
                return self._err(400, "auto.hours لازم بين 1 و 720")
            store.put("auto", {"on": a["on"], "hours": hours})
        return self._json(200, {"ok": True})


# ============================================================
# Server
# ============================================================
class Server:
    def __init__(self, engine, port=0, on_quit=None):
        self.engine = engine
        self.on_quit_cb = on_quit or (lambda: None)
        self.token = secrets.token_urlsafe(24)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.httpd.daemon_threads = True
        self.httpd.engine = engine
        self.httpd.token = self.token
        self.httpd.on_quit = self.on_quit_cb

        self.port = self.httpd.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}/?t={self.token}"
        self._thread = None

    def start(self):
        self._thread = threading.Thread(
            target=self.httpd.serve_forever,
            daemon=True,
            name="sg-server",
        )
        self._thread.start()
        return self

    def stop(self):
        try:
            self.httpd.shutdown()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.httpd.server_close()
        except Exception:  # noqa: BLE001
            pass