"""اكتشاف الألعاب: من القاعدة + Steam userdata + "اكتشاف ذكي" لفولدرات شكلها تخزينات."""
import os
import time
from pathlib import Path

from . import backup, games_db
from . import paths as P

SAVE_EXT = {".sav", ".save", ".sl2", ".sl3", ".dsav", ".sgd", ".savx", ".profile", ".slot", ".ess", ".fos", ".rmgsave", ".lsv", ".dat"}
SAVE_WORDS = ("save", "saves", "savegames", "savedata", "profiles", "slots")
JUNK = {"microsoft", "google", "mozilla", "temp", "packages", "programs", "discord", "steam", "nvidia", "nvidia corporation", "adobe", "intel",
        "amd", "crashdumps", "d3dscache", "onedrive", "python", "pip", "npm", "code", "slack", "zoom", "teams", "spotify", "edge", "chrome",
        "epic", "epicgameslauncher", "ubisoft", "unity", "unity technologies", "overwolf", "obs-studio", "vlc", "7-zip", "winrar", "whatsapp",
        "telegram desktop", "visual studio", "jetbrains", "docker", "node", "yarn", "git", "claude", "anthropic", "saveguardian",
        "my games", "saved games", "desktop", "downloads", "my music", "my pictures", "my videos", "custom office templates", "wondershare"}
SKIP_APPIDS = {7, 760, 0}


def _nested(a, b):
    na, nb = os.path.normcase(str(a)), os.path.normcase(str(b))
    return na == nb or na.startswith(nb.rstrip("\\/") + os.sep)


def _drop_nested(entries):
    out = []
    for e in entries:
        if any(o is not e and _nested(e["abs"], o["abs"]) and not _nested(o["abs"], e["abs"]) for o in entries):
            continue
        if not any(_nested(e["abs"], o["abs"]) and _nested(o["abs"], e["abs"]) for o in out):
            out.append(e)
    return out


def _mk(gid, name, kind, entries, appid=None):
    files = size = 0
    latest = 0.0
    approx = False
    for e in entries:
        try:
            n, s, m, a = backup.scan_entry(e["abs"])
        except OSError:
            continue
        files, size, latest, approx = files + n, size + s, max(latest, m), approx or a
    return {"id": gid, "name": name, "kind": kind, "appid": appid, "entries": entries, "files": files, "bytes": size, "mtime": latest, "approx": approx}


def known_games(r):
    out = []
    has_steam = bool(r.bases("STEAM"))
    for g in games_db.GAMES:
        entries = [{"path": r.tokenize(ab), "abs": ab} for tp in g["paths"] for ab in r.expand(tp)]
        if g["appid"] and has_steam:
            entries += [{"path": r.tokenize(ab), "abs": ab} for ab in r.expand(f"{{STEAM}}/userdata/*/{g['appid']}/remote")]
        entries = _drop_nested(entries)
        if entries:
            gm = _mk(g["id"], g["name"], "db", entries, g["appid"])
            if gm["files"]:
                out.append(gm)
    return out


def steam_games(r, skip_appids=()):
    """ألعاب Steam اللي ليها Cloud/remote saves ومش في القاعدة. الأسماء من appmanifest المحلي."""
    out = {}
    for steam in r.bases("STEAM"):
        ud = Path(steam) / "userdata"
        if not ud.is_dir():
            continue
        names = P.steam_app_names(steam)
        for uid in ud.iterdir():
            if not uid.is_dir() or not uid.name.isdigit():
                continue
            for app in uid.iterdir():
                if not app.name.isdigit() or int(app.name) in SKIP_APPIDS or int(app.name) in skip_appids:
                    continue
                remote = app / "remote"
                if remote.is_dir():
                    out.setdefault(int(app.name), []).append({"path": r.tokenize(remote), "abs": remote})
    games = []
    for appid, entries in out.items():
        name = next((n for s in r.bases("STEAM") for a, n in P.steam_app_names(s).items() if a == appid), f"Steam App {appid}")
        g = _mk(f"steam_{appid}", name, "steam", entries, appid)
        if g["files"]:
            games.append(g)
    return games


def looks_like_saves(path, max_entries=600, depth=4):
    seen = 0
    base_depth = len(Path(path).parts)
    for root, dirs, files in os.walk(path):
        if len(Path(root).parts) - base_depth >= depth:
            dirs[:] = []
        if any(w in os.path.basename(root).lower() for w in SAVE_WORDS) and files:
            return True
        for f in files:
            seen += 1
            if os.path.splitext(f)[1].lower() in SAVE_EXT or "save" in f.lower():
                return True
        seen += len(dirs)
        if seen > max_entries:
            break
    return False


def candidates(r, known_abs, budget=6.0, limit=60):
    """مجلدات شكلها تخزينات لألعاب مش في القاعدة (اقتراحات، المستخدم هو اللي يضيفها)."""
    t0 = time.time()
    roots = []
    for b in r.bases("DOCUMENTS"):
        roots += [(Path(b) / "My Games", 1), (Path(b), 1)]
    roots += [(b, 1) for b in r.bases("SAVEDGAMES") + r.bases("APPDATA") + r.bases("LOCALAPPDATA")]
    roots += [(b, 2) for b in r.bases("LOCALLOW")]
    out, seen = [], set()
    for root, lvl in roots:
        if not Path(root).is_dir():
            continue
        level = [Path(root)]
        for _ in range(lvl):
            nxt = []
            for d in level:
                try:
                    nxt += [c for c in d.iterdir() if c.is_dir()]
                except OSError:
                    continue
            level = nxt
        for c in level:
            if time.time() - t0 > budget or len(out) >= limit:
                return out
            key = os.path.normcase(str(c))
            if key in seen or c.name.lower() in JUNK or c.name.startswith("."):
                continue
            seen.add(key)
            if any(_nested(c, k) or _nested(k, c) for k in known_abs):
                continue
            try:
                if looks_like_saves(c):
                    n, s, m, _a = backup.scan_entry(c)
                    if n:
                        out.append({"name": c.name, "abs": str(c), "path": r.tokenize(c), "files": n, "bytes": s, "mtime": m})
            except OSError:
                continue
    return out
