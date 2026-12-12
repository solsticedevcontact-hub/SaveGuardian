"""المحرك: مسح الألعاب، تشغيل النسخ/الاسترجاع في الخلفية (مع نسبة تقدّم)، والنسخ التلقائي المجدول."""
import hashlib
import os
import threading
import time
from pathlib import Path

from . import __version__, backup, discover, store
from . import paths as P
from .logs import log

STALE_GRACE = 2.0      # ثواني سماح بين وقت النسخة وآخر تعديل
SCAN_EVERY = 600       # إعادة مسح الألعاب لو الواجهة مفتوحة (ثواني)


def _drive(p):
    return os.path.splitdrive(str(p))[0].lower()


class Engine:
    def __init__(self, resolver=None, notify=None):
        self.r = resolver or P.Resolver()
        self.notify = notify or (lambda t, m: None)
        self.lock = threading.RLock()
        self.rev = 1
        self.stop = threading.Event()
        self.wake = threading.Event()
        self.cancel = threading.Event()
        self.games, self.candidates = [], []
        self.scanning, self.scanned_at = False, 0.0
        self.job = {"running": False, "kind": "", "done": 0, "total": 0, "current": "", "result": None, "error": "", "id": 0}
        self._bk = (None, [])
        self.auto_msg = ""

    def touch(self):
        with self.lock:
            self.rev += 1

    # ---------------- الإعدادات ----------------
    def dest(self):
        d = store.get("dest")
        if d:
            return Path(d)
        docs = self.r.bases("DOCUMENTS")
        return Path(docs[0] if docs else Path.home()) / "SaveGuardian Backups"

    def safety_dir(self):
        return store.DIR / "safety"

    # ---------------- المسح ----------------
    def custom_games(self):
        out = []
        for c in store.get("custom"):
            p = Path(c["path"])
            entries = [{"path": self.r.tokenize(p), "abs": p}] if p.exists() else []
            g = discover._mk(c["id"], c["name"], "custom", entries)
            g["missing"] = not entries
            out.append(g)
        return out

    def scan(self, wait=False):
        with self.lock:
            if self.scanning:
                return False
            self.scanning = True
        self.touch()

        def run():
            try:
                known = discover.known_games(self.r)
                skip = {g["appid"] for g in known if g["appid"]}
                steam = discover.steam_games(self.r, skip)
                games = known + steam + self.custom_games()
                cands = discover.candidates(self.r, [e["abs"] for g in games for e in g["entries"]])
                with self.lock:
                    self.games, self.candidates, self.scanned_at = games, cands, time.time()
            except Exception:  # noqa
                log.exception("scan failed")
            finally:
                with self.lock:
                    self.scanning = False
                self.touch()

        t = threading.Thread(target=run, daemon=True)
        t.start()
        if wait:
            t.join()
        return True

    # ---------------- الحالة ----------------
    def _status(self, g):
        last = store.get("last").get(g["id"], 0)
        if not last:
            return "none", 0
        return ("stale" if g["mtime"] > last + STALE_GRACE else "safe"), last

    def backups(self):
        d = self.dest()
        try:
            sig = (str(d), d.stat().st_mtime if d.exists() else 0, len(list(d.glob(backup.PREFIX + "*.zip"))) if d.exists() else 0)
        except OSError:
            sig = (str(d), 0, 0)
        if self._bk[0] != sig:
            self._bk = (sig, backup.list_backups(d))
        return self._bk[1]

    def state(self):
        hidden, now = set(store.get("hidden")), time.time()
        with self.lock:
            games = list(self.games)
            cands = list(self.candidates)
            job = dict(self.job)
            scanning = self.scanning
        out = []
        for g in games:
            status, last = self._status(g)
            out.append({"id": g["id"], "name": g["name"], "kind": g["kind"], "appid": g["appid"], "files": g["files"], "bytes": g["bytes"],
                        "approx": g.get("approx", False), "mtime": g["mtime"], "status": status, "last": last, "hidden": g["id"] in hidden,
                        "missing": g.get("missing", False), "paths": [str(e["abs"]) for e in g["entries"]]})
        vis = [g for g in out if not g["hidden"] and not g["missing"]]
        safe = sum(1 for g in vis if g["status"] == "safe")
        bks = self.backups()
        d = self.dest()
        drives = {_drive(e["abs"]) for g in games for e in g["entries"]} - {""}
        return {
            "rev": self.rev, "now": now, "version": __version__, "games": out, "candidates": cands, "backups": bks, "job": job, "scanning": scanning,
            "scanned_at": self.scanned_at, "dest": str(d), "dest_custom": bool(store.get("dest")), "dest_exists": d.exists(),
            "same_drive": bool(drives) and _drive(d) in drives,
            "settings": {"keep": store.get("keep"), "level": store.get("level"), "auto": store.get("auto"), "asked_autostart": store.get("asked_autostart")},
            "summary": {"games": len(vis), "safe": safe, "stale": sum(1 for g in vis if g["status"] == "stale"),
                        "none": sum(1 for g in vis if g["status"] == "none"), "bytes": sum(g["bytes"] for g in vis),
                        "protection": round(safe / len(vis) * 100) if vis else 0, "last_backup": max([b["created"] for b in bks if b.get("ok")] or [0]),
                        "backups": len(bks), "stats": store.get("stats")},
            "auto_msg": self.auto_msg,
        }

    # ---------------- المهام ----------------
    def _begin(self, kind):
        with self.lock:
            if self.job["running"]:
                return None
            self.cancel.clear()
            self.job = {"running": True, "kind": kind, "done": 0, "total": 0, "current": "", "result": None, "error": "", "id": self.job["id"] + 1}
            return self.job["id"]

    def _progress(self, done, total, name):
        j = self.job
        j["done"], j["total"], j["current"] = done, total, name
        if done % 25 == 0 or done == total:
            self.touch()

    def _finish(self, result=None, error=""):
        with self.lock:
            self.job.update(running=False, result=result, error=error)
        self.touch()

    def start_backup(self, ids=None, auto=False):
        """بيرجّع (نجح؟, رسالة). ids=None ← كل الألعاب الظاهرة."""
        with self.lock:
            hidden = set(store.get("hidden"))
            pick = [g for g in self.games if not g.get("missing") and g["entries"] and g["id"] not in hidden and (ids is None or g["id"] in ids)]
        if not pick:
            return False, "مفيش ألعاب متحددة للنسخ"
        if self._begin("backup") is None:
            return False, "فيه عملية شغالة دلوقتي"
        dest, level, keep = self.dest(), store.get("level"), store.get("keep")

        def run():
            try:
                games = [{"id": g["id"], "name": g["name"], "entries": g["entries"]} for g in pick]
                res = backup.create_backup(games, dest, level=level, progress=self._progress, cancel=self.cancel)
                now = time.time()
                included = {m["id"] for m in backup.read_manifest(res["path"])["games"]}
                store.update("last", lambda d: d.update({gid: now for gid in included}))
                store.update("stats", lambda s: s.update(backups=s.get("backups", 0) + 1))
                res["removed"] = backup.prune(dest, keep)
                self._finish(res)
                self.notify("🛡️ Save Guardian", f"اتحمت {res['games']} لعبة ({backup.fmt_size(res['bytes'])})")
            except backup.BackupError as e:
                self._finish(error=str(e))
            except Exception as e:  # noqa
                log.exception("backup failed")
                self._finish(error="خطأ غير متوقع: " + str(e)[:120])

        threading.Thread(target=run, daemon=True).start()
        return True, "بدأت النسخة"

    def plan_restore(self, path, game_ids=None):
        m = backup.read_manifest(path)
        ids = set(game_ids) if game_ids else {g["id"] for g in m["games"]}
        items = backup.plan_restore(m, ids, self.r)
        return {"created": m.get("created"), "host": m.get("host", ""), "games": [{"id": g["id"], "name": g.get("name", g["id"])} for g in m["games"]],
                "items": items}

    def start_restore(self, path, game_ids, allow_custom=False):
        plan = self.plan_restore(path, game_ids)
        items = [i for i in plan["items"] if not (i["custom"] and not allow_custom)]
        if not [i for i in items if not i["blocked"]]:
            return False, "مفيش حاجة تتسترجع (كله محجوب أو محتاج موافقتك)"
        if self._begin("restore") is None:
            return False, "فيه عملية شغالة دلوقتي"

        def run():
            try:
                res = backup.restore(path, items, safety_dir=self.safety_dir(), progress=self._progress, cancel=self.cancel)
                store.update("stats", lambda s: s.update(restores=s.get("restores", 0) + 1))
                self._finish(res)
                self.notify("♻️ Save Guardian", f"اترجّع {res['files']} ملف")
                self.scan()
            except backup.BackupError as e:
                self._finish(error=str(e))
            except Exception as e:  # noqa
                log.exception("restore failed")
                self._finish(error="خطأ غير متوقع: " + str(e)[:120])

        threading.Thread(target=run, daemon=True).start()
        return True, "بدأ الاسترجاع"

    def delete_backup(self, path):
        p = Path(path)
        d = self.dest()
        if p.name.startswith(backup.PREFIX) and p.suffix == ".zip" and p.parent.resolve() == d.resolve() and p.exists():
            p.unlink()
            self.touch()
            return True
        return False

    # ---------------- إدارة الألعاب ----------------
    def add_custom(self, name, path):
        p = Path(path)
        if not p.is_absolute() or not p.exists():
            raise ValueError("المسار مش موجود")
        if backup.blocked_target(p):
            raise ValueError("المكان ده محجوب (نظام/بدء التشغيل)")
        gid = "custom_" + hashlib.sha1(os.path.normcase(str(p)).encode()).hexdigest()[:8]
        if any(c["id"] == gid for c in store.get("custom")):
            raise ValueError("المسار ده مضاف قبل كده")
        store.update("custom", lambda l: l.append({"id": gid, "name": name.strip()[:60] or p.name, "path": str(p)}))
        self.scan()
        return gid

    def remove_custom(self, gid):
        store.update("custom", lambda l: [c for c in l if c["id"] != gid])
        self.scan()

    def set_hidden(self, gid, hidden):
        def f(l):
            s = set(l)
            (s.add if hidden else s.discard)(gid)
            return sorted(s)
        store.update("hidden", f)
        self.touch()

    def allowed_open(self, path):
        """فتح مكان في Explorer: بس لو جوه مكان النسخ أو مسارات الألعاب المعروفة."""
        p = Path(path)
        roots = [self.dest(), self.safety_dir()] + [e["abs"] for g in self.games for e in g["entries"]]
        return any(discover._nested(p, r) for r in roots) and p.exists()

    # ---------------- الحلقة (مسح + نسخ تلقائي) ----------------
    def auto_due(self):
        a = store.get("auto")
        if not a.get("on"):
            return False
        return time.time() - store.get("last_auto") >= max(1, int(a.get("hours", 24))) * 3600

    def tick(self):
        if time.time() - self.scanned_at > SCAN_EVERY and not self.scanning:
            self.scan()
        if self.auto_due() and not self.job["running"] and self.games:
            store.put("last_auto", time.time())
            d = self.dest()
            if not d.exists() and (not d.parent.exists() or store.get("stats").get("backups", 0) > 0):   # فلاشة/هارد مش موصّل
                self.auto_msg = "النسخ التلقائي اتأجّل: مكان النسخ مش متاح (الفلاشة/الهارد مش موصّل؟)"
                self.touch()
                return
            if any(self._status(g)[0] != "safe" for g in self.games if g["id"] not in store.get("hidden") and not g.get("missing")):
                ok, msg = self.start_backup(None, auto=True)
                self.auto_msg = "" if ok else msg
                self.touch()

    def loop(self):
        self.scan()
        while not self.stop.is_set():
            try:
                self.tick()
            except Exception:  # noqa
                log.exception("tick failed")
            self.wake.wait(30)
            self.wake.clear()
