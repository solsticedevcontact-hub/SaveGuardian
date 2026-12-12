"""قلب البرنامج: النسخ الاحتياطي (ZIP + manifest) والاسترجاع الآمن.

أمان الاسترجاع (لأن ملف ZIP ممكن ييجي من حد تاني):
  • الـ manifest بيتفحص: tokens معروفة بس، ممنوع .. أو مسارات مطلقة جوه المسار.
  • كل ملف بيتفك بيتأكد إنه جوه فولدر الهدف (حماية Zip-Slip).
  • مجلدات النظام وStartup محجوبة.
  • قبل ما يستبدل أي حاجة بيعمل نسخة أمان من الموجود حالياً (PreRestore) تقدر ترجع لها.
"""
import json
import os
import re
import shutil
import socket
import time
import zipfile
import zlib
from datetime import datetime
from pathlib import Path

from . import __version__
from . import paths as P

PREFIX = "SaveGuardian_"
SAFETY_PREFIX = "PreRestore_"
SKIP_NAMES = {"thumbs.db", "desktop.ini"}
MAX_FILES = 300_000
SAFETY_KEEP = 5


class BackupError(Exception):
    pass


def fmt_size(n):
    n = float(n)
    for u in ("B", "KB", "MB", "GB"):
        if n < 1024 or u == "GB":
            return f"{n:.0f} {u}" if u == "B" else f"{n:.1f} {u}"
        n /= 1024


# ---------------- مسح الملفات ----------------
def walk_files(path, limit=MAX_FILES):
    """[(Path, rel_posix, size, mtime)] — لو path ملف يرجّع الملف نفسه."""
    path = Path(path)
    out = []
    if path.is_file():
        st = path.stat()
        return [(path, path.name, st.st_size, st.st_mtime)]
    for root, dirs, files in os.walk(path, followlinks=False):
        dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(root, d))]
        for f in files:
            if f.lower() in SKIP_NAMES:
                continue
            full = os.path.join(root, f)
            try:
                if os.path.islink(full):
                    continue
                st = os.stat(full)
            except OSError:
                continue
            out.append((Path(full), Path(os.path.relpath(full, path)).as_posix(), st.st_size, st.st_mtime))
            if len(out) > limit:
                raise BackupError("الفولدر ده فيه ملفات كتير جداً: " + str(path))
    return out


def scan_entry(path, cap=20000):
    """(عدد الملفات, الحجم, آخر تعديل, تقريبي؟) سريع للعرض في الواجهة."""
    path = Path(path)
    if path.is_file():
        st = path.stat()
        return 1, st.st_size, st.st_mtime, False
    n = size = 0
    latest = 0.0
    for root, _d, files in os.walk(path, followlinks=False):
        for f in files:
            if f.lower() in SKIP_NAMES:
                continue
            try:
                st = os.stat(os.path.join(root, f))
            except OSError:
                continue
            n += 1
            size += st.st_size
            latest = max(latest, st.st_mtime)
            if n >= cap:
                return n, size, latest, True
    return n, size, latest, False


# ---------------- إنشاء نسخة ----------------
def create_backup(games, dest_dir, *, level=6, progress=None, cancel=None, prefix=PREFIX, now=None):
    """games: [{"id","name","entries":[{"path": tokenpath, "abs": Path}]}] ← dict بنتيجة النسخة."""
    dest = Path(dest_dir)
    try:
        dest.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise BackupError("مقدرتش أعمل/أفتح مكان النسخ: " + str(e)) from e
    plan, total_files, total_bytes = [], 0, 0
    for g in games:
        entries = []
        for idx, e in enumerate(g["entries"]):
            try:
                files = walk_files(e["abs"])
            except OSError:
                continue
            if files:
                entries.append((idx, e, files))
                total_files += len(files)
                total_bytes += sum(f[2] for f in files)
        if entries:
            plan.append((g, entries))
    if not total_files:
        raise BackupError("مفيش ملفات تخزين تتحفظ")
    try:
        free = shutil.disk_usage(dest).free
    except OSError:
        free = None
    if free is not None and free < total_bytes:
        raise BackupError(f"المساحة مش كفاية في مكان النسخ (محتاج {fmt_size(total_bytes)} وفاضل {fmt_size(free)})")

    stamp = datetime.fromtimestamp(now or time.time()).strftime("%Y-%m-%d_%H%M%S")
    final = dest / f"{prefix}{stamp}.zip"
    n = 2
    while final.exists():
        final = dest / f"{prefix}{stamp}_{n}.zip"
        n += 1
    part = final.with_suffix(".zip.part")
    manifest = {"app": "SaveGuardian", "format": 1, "version": __version__, "created": now or time.time(),
                "host": socket.gethostname(), "games": []}
    done, skipped = 0, []
    try:
        with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED, compresslevel=level, allowZip64=True) as zf:
            for g, entries in plan:
                mg = {"id": g["id"], "name": g["name"], "entries": []}
                for idx, e, files in entries:
                    written = wbytes = 0
                    for full, rel, size, _mt in files:
                        if cancel is not None and cancel.is_set():
                            raise BackupError("اتلغت العملية")
                        try:
                            zf.write(full, f"data/{g['id']}/{idx}/{rel}")
                            written += 1
                            wbytes += size
                        except OSError as ex:  # ملف مقفول/بيتكتب فيه دلوقتي
                            skipped.append(f"{g['name']}: {rel} ({str(ex)[:60]})")
                        done += 1
                        if progress:
                            progress(done, total_files, g["name"])
                    mg["entries"].append({"idx": idx, "path": e["path"], "kind": "file" if Path(e["abs"]).is_file() else "dir",
                                          "files": written, "bytes": wbytes})
                manifest["games"].append(mg)
            zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=1))
        try:
            with zipfile.ZipFile(part) as zf:
                bad = zf.testzip()
        except (zipfile.BadZipFile, OSError, zlib.error) as e:
            bad = str(e)[:80]
        if bad:
            raise BackupError("النسخة طلعت تالفة عند الملف: " + bad)
        part.replace(final)
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    return {"path": str(final), "games": len(plan), "files": done - len(skipped), "bytes": total_bytes,
            "zip_bytes": final.stat().st_size, "skipped": skipped}


# ---------------- قراءة / فحص ----------------
def read_manifest(path):
    try:
        with zipfile.ZipFile(path) as zf:
            info = zf.getinfo("manifest.json")
            if info.file_size > 5_000_000:
                raise BackupError("manifest كبير بشكل مريب")
            m = json.loads(zf.read(info).decode("utf-8"))
    except (zipfile.BadZipFile, KeyError, ValueError, OSError) as e:
        raise BackupError("الملف ده مش نسخة Save Guardian سليمة") from e
    if not isinstance(m, dict) or m.get("app") != "SaveGuardian" or m.get("format") != 1 or not isinstance(m.get("games"), list):
        raise BackupError("الملف ده مش نسخة Save Guardian سليمة")
    for g in m["games"]:
        if not isinstance(g, dict) or not isinstance(g.get("id"), str) or not isinstance(g.get("entries"), list) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,80}", g["id"]):
            raise BackupError("manifest فيه بيانات غلط")
        for e in g["entries"]:
            if not isinstance(e, dict) or not isinstance(e.get("path"), str) or not isinstance(e.get("idx"), int):
                raise BackupError("manifest فيه بيانات غلط")
    return m


def summarize(path):
    m = read_manifest(path)
    files = sum(e.get("files", 0) for g in m["games"] for e in g["entries"])
    size = sum(e.get("bytes", 0) for g in m["games"] for e in g["entries"])
    p = Path(path)
    return {"path": str(p), "name": p.name, "created": m.get("created") or p.stat().st_mtime, "host": m.get("host", ""),
            "games": [{"id": g["id"], "name": g.get("name", g["id"])} for g in m["games"]], "files": files, "bytes": size,
            "zip_bytes": p.stat().st_size, "ok": True}


def list_backups(dest):
    out = []
    d = Path(dest) if dest else None
    if not d or not d.is_dir():
        return out
    for p in sorted(d.glob(PREFIX + "*.zip"), key=lambda x: x.stat().st_mtime, reverse=True):
        try:
            out.append(summarize(p))
        except (BackupError, OSError) as e:
            out.append({"path": str(p), "name": p.name, "ok": False, "error": str(e), "games": [], "files": 0, "bytes": 0,
                        "zip_bytes": p.stat().st_size, "created": p.stat().st_mtime})
    return out


def verify(path):
    """بيفحص سلامة الـ ZIP كله (CRC) وإن عدد الملفات مطابق للـ manifest."""
    m = read_manifest(path)
    expected = sum(e.get("files", 0) for g in m["games"] for e in g["entries"])
    try:
        with zipfile.ZipFile(path) as zf:
            bad = zf.testzip()
            have = sum(1 for n in zf.namelist() if n.startswith("data/") and not n.endswith("/"))
    except (zipfile.BadZipFile, OSError, zlib.error) as e:
        return {"ok": False, "error": "الملف تالف: " + str(e)[:80]}
    if bad:
        return {"ok": False, "error": "ملف تالف: " + bad}
    if have != expected:
        return {"ok": False, "error": f"عدد الملفات مش مطابق ({have} بدل {expected})"}
    return {"ok": True, "files": have}


def prune(dest, keep, prefix=PREFIX):
    """بيمسح أقدم نسخ البرنامج بس (بنفس الاسم) ويسيب آخر `keep`."""
    files = sorted(Path(dest).glob(prefix + "*.zip"), key=lambda x: x.stat().st_mtime, reverse=True)
    removed = []
    for old in files[max(1, int(keep)):]:
        try:
            old.unlink()
            removed.append(old.name)
        except OSError:
            pass
    return removed


# ---------------- الاسترجاع ----------------
def blocked_target(p):
    p = Path(p)
    s = str(p).lower().replace("/", "\\")
    if p.parent == p:
        return "جذر الدرايف"
    if re.search(r"\\start menu\\|\\startup(\\|$)", s):
        return "مجلد بدء التشغيل (محجوب لأمانك)"
    root = os.environ.get("SystemRoot")
    root = root.lower().replace("/", "\\") if root else None
    if root and (s == root or s.startswith(root + "\\")):
        return "مجلد النظام (محجوب لأمانك)"
    if os.path.normcase(os.path.expanduser("~")) == os.path.normcase(str(p)):
        return "فولدر المستخدم نفسه"
    return None


def plan_restore(manifest, game_ids, resolver):
    items = []
    for g in manifest["games"]:
        if g["id"] not in game_ids:
            continue
        for e in g["entries"]:
            item = {"gid": g["id"], "name": g.get("name", g["id"]), "idx": e["idx"], "path": e["path"], "kind": e.get("kind", "dir"),
                    "files": int(e.get("files", 0)), "bytes": int(e.get("bytes", 0)), "target": "", "exists": False, "custom": False, "blocked": None}
            try:
                token, rest = P.split_token(e["path"])
                item["custom"] = token == "ABS"
                target = Path(os.path.normpath(rest)) if token == "ABS" else resolver.primary(e["path"])
                if token == "ABS" and not target.is_absolute():
                    raise P.PathError("مسار مخصص مش مطلق")
                item["target"] = str(target)
                item["exists"] = target.exists()
                item["blocked"] = blocked_target(target)
            except P.PathError as ex:
                item["blocked"] = str(ex)
            items.append(item)
    return items


def _inside(base, target):
    b, t = os.path.realpath(base), os.path.realpath(target)
    return t == b or t.startswith(b.rstrip("\\/") + os.sep)


def restore(zip_path, items, *, safety_dir, progress=None, cancel=None, snapshot=True):
    """بيرجّع الملفات لأماكنها. items جاية من plan_restore (المحجوبة بتتجاهل)."""
    items = [i for i in items if not i["blocked"]]
    if not items:
        raise BackupError("مفيش حاجة تتسترجع (كله محجوب أو فاضي)")
    snap_path = None
    if snapshot:
        snap_games = {}
        for it in items:
            if it["exists"]:
                snap_games.setdefault(it["gid"], {"id": it["gid"], "name": it["name"], "entries": []})["entries"].append(
                    {"path": it["path"], "abs": Path(it["target"])})
        if snap_games:
            try:
                snap_path = create_backup(list(snap_games.values()), safety_dir, prefix=SAFETY_PREFIX)["path"]
                prune(safety_dir, SAFETY_KEEP, SAFETY_PREFIX)
            except BackupError as e:
                if "مفيش ملفات" not in str(e):
                    raise BackupError("مقدرتش أعمل نسخة أمان قبل الاسترجاع (" + str(e) + ") فوقفت عشان متخسرش حاجة") from e
    total = sum(i["files"] for i in items) or 1
    done = wbytes = 0
    errors = []
    with zipfile.ZipFile(zip_path) as zf:
        names = zf.infolist()
        for it in items:
            prefix = f"data/{it['gid']}/{it['idx']}/"
            target = Path(it["target"])
            for info in names:
                if not info.filename.startswith(prefix) or info.filename.endswith("/"):
                    continue
                if cancel is not None and cancel.is_set():
                    raise BackupError("اتلغت العملية")
                rel = info.filename[len(prefix):].replace("\\", "/")   # \ في الـ ZIP = traversal على ويندوز
                parts = [p for p in rel.split("/") if p]
                if not parts or any(p in ("..", ".") or ":" in p or p.startswith("\\") for p in parts):
                    errors.append(f"اسم ملف مش آمن اتجاهل: {rel[:60]}")
                    continue
                dest = target if it["kind"] == "file" else target.joinpath(*parts)
                base = target.parent if it["kind"] == "file" else target
                if not _inside(base, dest):
                    errors.append(f"محاولة خروج من الفولدر اتمنعت: {rel[:60]}")
                    continue
                try:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    tmp = dest.with_name(dest.name + ".sgtmp")
                    with zf.open(info) as src, open(tmp, "wb") as out:
                        shutil.copyfileobj(src, out, 1024 * 1024)
                    os.replace(tmp, dest)
                    ts = time.mktime(info.date_time + (0, 0, -1))
                    os.utime(dest, (ts, ts))
                    wbytes += info.file_size
                except (OSError, zlib.error, zipfile.BadZipFile) as ex:
                    errors.append(f"{it['name']}: {rel[:50]} ({str(ex)[:60]})")
                    Path(str(dest) + ".sgtmp").unlink(missing_ok=True)
                done += 1
                if progress:
                    progress(done, total, it["name"])
    return {"files": done - len(errors), "bytes": wbytes, "errors": errors, "snapshot": snap_path, "games": len({i["gid"] for i in items})}
