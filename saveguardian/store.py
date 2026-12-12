"""إعدادات وحالة البرنامج (JSON في ~/.saveguardian) بكتابة ذرّية."""
import json
import threading
from pathlib import Path

DIR = Path.home() / ".saveguardian"
_lock = threading.RLock()
DEFAULTS = {
    "dest": "", "keep": 10, "level": 6,
    "auto": {"on": False, "hours": 24},
    "custom": [],          # [{id, name, path}]
    "hidden": [],          # ids ألعاب مخفية
    "last": {},            # id لعبة ← وقت آخر نسخة
    "last_auto": 0, "asked_autostart": False,
    "stats": {"backups": 0, "restores": 0},
}


def _file():
    return DIR / "settings.json"


def _read():
    try:
        d = json.loads(_file().read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def get(key):
    with _lock:
        v = _read().get(key, DEFAULTS[key])
    return json.loads(json.dumps(v))


def put(key, value):
    with _lock:
        d = _read()
        d[key] = value
        DIR.mkdir(parents=True, exist_ok=True)
        tmp = _file().with_suffix(".tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(_file())


def update(key, fn):
    with _lock:
        v = get(key)
        out = fn(v)
        put(key, v if out is None else out)
