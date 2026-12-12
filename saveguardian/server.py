"""سيرفر محلي (127.0.0.1 بس) للواجهة + API. توكن عشوائي لكل تشغيل وفحص Host (ضد DNS-rebinding وأي موقع تاني)."""
import json
import os
import re
import secrets
import socket
import socketserver
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, urlparse

from . import autostart, dialogs, store
from .logs import log, path as log_path

# ==========================================
# الحل السحري لمشكلة جيت هاب (GitHub Actions)
# منع بايثون من محاولة عمل DNS Lookup للـ localhost لأنه بيفشل في السيرفرات
socket.getfqdn = lambda ip: ip
# ==========================================

PREFERRED_PORT = 47664
CSP = ("default-src 'none'; img-src https: data:; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
       "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


def find_page():
    roots = [Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent)), Path(__file__).resolve().parent.parent]
    for root in roots:
        for rel in ("web/index.html", "saveguardian/web/index.html", "docs/index.html"):
            if (root / rel).exists():
                return root / rel
    raise FileNotFoundError("مش لاقي index.html: لازم يبقى في web/ جنب main.py")


class ApiFail(Exception):
    def __init__(self, msg, code=400):
        super().__init__(msg)
        self.code = code


def _zip_path(v):
    p = Path(str(v or "").strip().strip('"'))
    if p.suffix.lower() != ".zip" or not p.is_file():
        raise ApiFail("اختار ملف نسخة (.zip) موجود")
    return str(p)


class SafeHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name = host
        self.server_port = port


class Server:
    def __init__(self, engine, on_quit=None, port=None):
        self.engine, self.on_quit = engine, on_quit or (lambda: None)
        self.token = secrets.token_urlsafe(24)
        self.httpd, self.port, self.html = None, port, None

    @property
    def url(self):
        return f"http://127.0.0.1:{self.port}/?t={self.token}"

    def start(self):
        handler = type("H", (_Handler,), {"app": self})
        last_err = None
        for port in ([self.port] if self.port is not None else [PREFERRED_PORT, 0]):
            try:
                self.httpd = SafeHTTPServer(("127.0.0.1", port), handler)
                break
            except Exception as e:
                last_err = e
                continue
        if self.httpd is None:
            raise OSError(f"مقدرتش أفتح بورت محلي: {last_err}")
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        return self

    def stop(self):
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()

    def page(self):
        if self.html is None:
            self.html = find_page().read_bytes()
        return self.html

    def get_state(self, q, b):
        if q.get("rev") == str(self.engine.rev):
            return {"same": True, "rev": self.engine.rev}
        st = self.engine.state()
        st["autostart"] = autostart.is_enabled()
        st["windows"] = sys.platform == "win32"
        return st

    def get_log(self, q, b):
        try:
            return {"text": log_path().read_bytes()[-12000:].decode("utf-8", "ignore")}
        except OSError:
            return {"text": "(السجل فاضي)"}

    def post_scan(self, q, b):
        return {"ok": self.engine.scan()}

    def post_backup(self, q, b):
        ids = b.get("ids")
        if ids is not None and (not isinstance(ids, list) or not all(isinstance(i, str) for i in ids)):
            raise ApiFail("ids غلط")
        ok, msg = self.engine.start_backup(ids)
        if not ok:
            raise ApiFail(msg)
        return {"ok": True, "message": msg}

    def post_cancel(self, q, b):
        self.engine.cancel.set()
        return {"ok": True}

    def post_restore_plan(self, q, b):
        from .backup import BackupError
        try:
            return self.engine.plan_restore(_zip_path(b.get("path")), b.get("games"))
        except BackupError as e:
            raise ApiFail(str(e))

    def post_restore_run(self, q, b):
        from .backup import BackupError
        games = b.get("games")
        if not isinstance(games, list) or not games:
            raise ApiFail("اختار لعبة واحدة على الأقل")
        try:
            ok, msg = self.engine.start_restore(_zip_path(b.get("path")), [str(g) for g in games], bool(b.get("allow_custom")))
        except BackupError as e:
            raise ApiFail(str(e))
        if not ok:
            raise ApiFail(msg)
        return {"ok": True}

    def post_verify(self, q, b):
        from .backup import BackupError, verify
        try:
            return verify(_zip_path(b.get("path")))
        except BackupError as e:
            return {"ok": False, "error": str(e)}

    def post_backup_delete(self, q, b):
        if not self.engine.delete_backup(str(b.get("path") or "")):
            raise ApiFail("مقدرتش أمسح النسخة دي")
        return {"ok": True}

    def post_open(self, q, b):
        p = str(b.get("path") or "")
        if not self.engine.allowed_open(p):
            raise ApiFail("المكان ده مش مسموح أفتحه")
        target = p if os.path.isdir(p) else os.path.dirname(p)
        try:
            if sys.platform == "win32":
                os.startfile(target)  # noqa
            elif sys.platform == "darwin":
                subprocess.Popen(["open", target])
            else:
                subprocess.Popen(["xdg-open", target])
        except OSError as e:
            raise ApiFail(str(e))
        return {"ok": True}

    def post_pick(self, q, b):
        kind = b.get("kind")
        if kind not in ("folder", "file"):
            raise ApiFail("نوع غلط")
        return {"path": dialogs.pick(kind)}

    def post_settings(self, q, b):
        e = self.engine
        if "dest" in b:
            d = str(b["dest"] or "").strip().strip('"')
            if d:
                p = Path(d)
                if not p.is_absolute():
                    raise ApiFail("اكتب مسار كامل (زي D:\\Backups)")
                try:
                    p.mkdir(parents=True, exist_ok=True)
                    probe = p / ".sg_write_test"
                    probe.write_text("ok")
                    probe.unlink()
                except OSError as ex:
                    raise ApiFail("مقدرتش أكتب في المكان ده: " + str(ex)[:80])
            store.put("dest", d)
        if "keep" in b:
            store.put("keep", max(1, min(200, int(b["keep"]))))
        if "level" in b:
            store.put("level", max(1, min(9, int(b["level"]))))
        if isinstance(b.get("auto"), dict):
            store.put("auto", {"on": bool(b["auto"].get("on")), "hours": max(1, min(24 * 30, int(b["auto"].get("hours", 24))))})
            e.auto_msg = ""
        e.touch()
        e.wake.set()
        return {"ok": True}

    def post_custom_add(self, q, b):
        try:
            gid = self.engine.add_custom(str(b.get("name") or ""), str(b.get("path") or "").strip().strip('"'))
        except ValueError as ex:
            raise ApiFail(str(ex))
        return {"ok": True, "id": gid}

    def post_custom_remove(self, q, b):
        self.engine.remove_custom(str(b.get("id") or ""))
        return {"ok": True}

    def post_hide(self, q, b):
        self.engine.set_hidden(str(b.get("id") or ""), bool(b.get("hidden", True)))
        return {"ok": True}

    def post_autostart(self, q, b):
        ok = autostart.set_enabled(bool(b.get("on")))
        store.put("asked_autostart", True)
        self.engine.touch()
        return {"ok": ok}

    def post_quit(self, q, b):
        threading.Thread(target=lambda: (time.sleep(0.3), self.on_quit()), daemon=True).start()
        return {"ok": True}


class _Handler(BaseHTTPRequestHandler):
    app = None
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        for k, v in (("Content-Type", ctype), ("Content-Length", str(len(body))), ("Cache-Control", "no-store"),
                     ("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "no-referrer"), ("Content-Security-Policy", CSP)):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _route(self, method):
        u = urlparse(self.path)
        q = dict(parse_qsl(u.query))
        if self.headers.get("Host", "") not in (f"127.0.0.1:{self.app.port}", f"localhost:{self.app.port}"):
            return self._send(403, {"error": "forbidden"})
        tok = self.headers.get("X-Token") or q.get("t") or ""
        authed = secrets.compare_digest(tok, self.app.token)
        try:
            if method == "GET" and u.path == "/":
                if not authed:
                    return self._send(403, "افتح البرنامج من الأيقونة اللي جنب الساعة".encode("utf-8"), "text/plain; charset=utf-8")
                return self._send(200, self.app.page(), "text/html; charset=utf-8")
            if not u.path.startswith("/api/"):
                return self._send(404, {"error": "not found"})
            if not authed:
                return self._send(401, {"error": "unauthorized"})
            body = {}
            if method == "POST":
                n = int(self.headers.get("Content-Length") or 0)
                if n > 65536:
                    return self._send(413, {"error": "too large"})
                raw = self.rfile.read(n) if n else b""
                body = json.loads(raw.decode("utf-8")) if raw else {}
                if not isinstance(body, dict):
                    raise ApiFail("body لازم يبقى object")
            fn = getattr(self.app, f"{method.lower()}_{u.path[5:].replace('/', '_')}", None)
            if not fn:
                return self._send(404, {"error": "not found"})
            return self._send(200, fn(q, body))
        except ApiFail as e:
            return self._send(e.code, {"error": str(e)})
        except (json.JSONDecodeError, ValueError, TypeError):
            return self._send(400, {"error": "طلب غلط"})
        except (BrokenPipeError, ConnectionResetError):
            return None
        except Exception as e:  # noqa
            log.exception("api error %s", u.path)
            return self._send(500, {"error": "خطأ داخلي: " + str(e)[:100]})

    def do_GET(self):
        self._route("GET")

    def do_POST(self):
        self._route("POST")