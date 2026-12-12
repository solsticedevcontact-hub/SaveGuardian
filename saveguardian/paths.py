"""مسارات ويندوز بالـ tokens: {DOCUMENTS}/My Games/... بدل C:\\Users\\اسمك\\...
عشان النسخة تتسترجع على جهاز تاني باسم مستخدم مختلف (أو Documents متحوّلة لـ OneDrive).
"""
import ctypes
import glob
import os
import re
import sys
from pathlib import Path

TOKENS = ("DOCUMENTS", "SAVEDGAMES", "APPDATA", "LOCALAPPDATA", "LOCALLOW", "USERPROFILE", "PUBLIC", "PROGRAMDATA", "STEAM", "PF86")
_TOKEN_RE = re.compile(r"^\{([A-Z0-9]+)\}(?:[/\\](.*))?$")


class PathError(ValueError):
    pass


def _dedupe(paths):
    out, seen = [], set()
    for p in paths:
        if p and str(p).lower() not in seen:
            seen.add(str(p).lower())
            out.append(Path(p))
    return out


class _GUID(ctypes.Structure):
    _fields_ = [("a", ctypes.c_ulong), ("b", ctypes.c_ushort), ("c", ctypes.c_ushort), ("d", ctypes.c_ubyte * 8)]


def _known_folder(guid):
    """FOLDERID → مسار حقيقي (بيراعي إن Documents/Saved Games ممكن تكون متحوّلة)."""
    try:
        g = _GUID()
        ctypes.windll.ole32.CLSIDFromString(guid, ctypes.byref(g))
        p = ctypes.c_wchar_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(g), 0, None, ctypes.byref(p)) == 0:
            val = p.value
            ctypes.windll.ole32.CoTaskMemFree(p)
            return val
    except Exception:  # noqa
        pass
    return None


def _steam_path():
    if sys.platform != "win32":
        return None
    try:
        import winreg
        for hive, key, val in ((winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
                               (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath")):
            try:
                with winreg.OpenKey(hive, key) as k:
                    return str(winreg.QueryValueEx(k, val)[0])
            except OSError:
                continue
    except ImportError:
        pass
    return None


def system_env():
    """token ← قايمة مسارات أساسية (الأولى هي الأساسية)."""
    home = Path(os.path.expanduser("~"))
    e = os.environ
    appdata = Path(e.get("APPDATA") or home / "AppData" / "Roaming")
    local = Path(e.get("LOCALAPPDATA") or home / "AppData" / "Local")
    docs = [_known_folder("{FDD39AD0-238F-46AF-ADB4-6C85480369C7}"), home / "Documents"]
    if e.get("OneDrive"):
        docs.append(Path(e["OneDrive"]) / "Documents")
    saved = [_known_folder("{4C5C32FF-BB9D-43B0-B5B4-2D72E54EAAA4}"), home / "Saved Games"]
    steam = _steam_path()
    return {
        "DOCUMENTS": _dedupe(docs), "SAVEDGAMES": _dedupe(saved), "APPDATA": [appdata], "LOCALAPPDATA": [local],
        "LOCALLOW": [local.parent / "LocalLow"], "USERPROFILE": [home], "PUBLIC": [Path(e.get("PUBLIC") or "C:/Users/Public")],
        "PROGRAMDATA": [Path(e.get("PROGRAMDATA") or "C:/ProgramData")],
        "PF86": [Path(e.get("ProgramFiles(x86)") or "C:/Program Files (x86)")],
        "STEAM": _dedupe([steam] if steam else [Path(e.get("ProgramFiles(x86)") or "C:/Program Files (x86)") / "Steam"]),
    }


def split_token(tp):
    """"{APPDATA}/EldenRing" ← ("APPDATA", ["EldenRing"]). بيرفض .. والـ tokens الغريبة. "abs:" للمسارات المخصصة."""
    if tp.startswith("abs:"):
        return "ABS", tp[4:]
    m = _TOKEN_RE.match(tp or "")
    if not m or m.group(1) not in TOKENS:
        raise PathError("مسار مش مدعوم: " + str(tp)[:80])
    parts = [p for p in re.split(r"[/\\]+", m.group(2) or "") if p]
    if any(p in ("..", ".") or ":" in p for p in parts):
        raise PathError("مسار مش آمن: " + tp[:80])
    return m.group(1), parts


class Resolver:
    def __init__(self, env=None):
        self.env = env if env is not None else system_env()

    def bases(self, token):
        return self.env.get(token, [])

    def expand(self, tp):
        """كل المسارات الموجودة فعلاً لـ token path (بيدعم * في الأسماء)."""
        token, rest = split_token(tp)
        if token == "ABS":
            return [Path(rest)] if os.path.exists(rest) else []
        out = []
        for base in self.bases(token):
            if not rest:
                hits = [str(base)]
            else:
                hits = glob.glob(os.path.join(glob.escape(str(base)), *rest))   # * في أسماء الفولدرات مسموح (مثلاً userdata/*)
            out += [Path(h) for h in hits if os.path.exists(h)]
        return _dedupe(out)

    def primary(self, tp):
        """مكان الاسترجاع: أول مسار موجود، وإلا الأساسي حتى لو لسه مش موجود."""
        token, rest = split_token(tp)
        if token == "ABS":
            return Path(rest)
        found = self.expand(tp)
        if found:
            return found[0]
        bases = self.bases(token)
        if not bases:
            raise PathError("الـ token مش متاح على الجهاز ده: " + token)
        return Path(bases[0], *rest)

    def tokenize(self, p):
        """مسار حقيقي ← token path (أطول base بيكسب)، أو abs: لو مش تحت أي base."""
        sp = os.path.normcase(str(p))
        best = None
        for token, bases in self.env.items():
            for b in bases:
                nb = os.path.normcase(str(b))
                if sp == nb or sp.startswith(nb.rstrip("\\/") + os.sep):
                    if best is None or len(nb) > len(best[1]):
                        best = (token, nb, b)
        if best:
            token, _nb, b = best
            rel = Path(p).relative_to(b)
            return "{" + token + "}" + ("/" + rel.as_posix() if str(rel) != "." else "")
        return "abs:" + str(p)


# ---------------- Steam (محلي بالكامل، من غير نت) ----------------
def steam_libraries(steam):
    libs = [Path(steam)]
    vdf = Path(steam) / "steamapps" / "libraryfolders.vdf"
    try:
        for m in re.finditer(r'"path"\s+"([^"]+)"', vdf.read_text(encoding="utf-8", errors="ignore")):
            libs.append(Path(m.group(1).replace("\\\\", "\\")))
    except OSError:
        pass
    return _dedupe(libs)


def steam_app_names(steam):
    """appid ← اسم اللعبة من appmanifest_*.acf (الألعاب المسطّبة بس)."""
    out = {}
    for lib in steam_libraries(steam):
        for f in glob.glob(str(lib / "steamapps" / "appmanifest_*.acf")):
            try:
                t = Path(f).read_text(encoding="utf-8", errors="ignore")
                a = re.search(r'"appid"\s+"(\d+)"', t)
                n = re.search(r'"name"\s+"([^"]+)"', t)
                if a and n:
                    out[int(a.group(1))] = n.group(1)
            except OSError:
                continue
    return out
