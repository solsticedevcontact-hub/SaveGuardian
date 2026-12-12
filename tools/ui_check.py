"""فحص حقيقي للواجهة بمتصفح Chromium بدون شاشة: بيعمل ألعاب وهمية، يضغط "احمي ألعابي"، يفتح الاسترجاع،
ويصوّر الصفحات. بيفشل لو فيه أي خطأ JavaScript.   python tools/ui_check.py [مجلد_الصور]"""
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from saveguardian import paths as P, store  # noqa: E402

root = Path(tempfile.mkdtemp())
store.DIR = root / "cfg"
home = root / "home"
SAVES = {"AppData/EldenRing/ER0000.sl2": 28_000_000, "Docs/Rockstar Games/GTA V/Profiles/SGTA50000": 700_000, "Docs/The Witcher 3/gamesaves/s1.sav": 4_000_000,
         "Docs/My Games/Skyrim Special Edition/Saves/q.ess": 9_000_000, "AppData/StardewValley/Saves/Farm_1/Farm_1": 600_000, "SG/CD Projekt Red/Cyberpunk 2077/s.dat": 11_000_000,
         "LocalAppData/Larian Studios/Baldur's Gate 3/PlayerProfiles/p.lsv": 40_000_000, "SG/Hades/Profile1.sav": 90_000, "AppData/IndieThing/Saves/slot1.sav": 5_000,
         "LocalLow/Team Cherry/Hollow Knight/user1.dat": 300_000}
for rel, n in SAVES.items():
    f = home / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(os.urandom(min(n, 200_000)) + b"\0" * 10)
env = {"APPDATA": [home / "AppData"], "LOCALAPPDATA": [home / "LocalAppData"], "LOCALLOW": [home / "LocalLow"], "DOCUMENTS": [home / "Docs"],
       "SAVEDGAMES": [home / "SG"], "USERPROFILE": [home]}
store.put("dest", str(root / "USB_Drive" / "GameBackups"))
from saveguardian.engine import Engine  # noqa: E402
from saveguardian.server import Server  # noqa: E402

eng = Engine(P.Resolver(env))
eng.scan(wait=True)
srv = Server(eng, port=0).start()
OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/sg_shots")
OUT.mkdir(parents=True, exist_ok=True)
errors = []
from playwright.sync_api import sync_playwright  # noqa: E402

with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1320, "height": 880})
    pg.on("pageerror", lambda e: errors.append("pageerror: " + str(e)))
    pg.on("console", lambda m: errors.append("console: " + m.text) if m.type == "error" and "ERR_" not in m.text and "Failed to load resource" not in m.text else None)
    pg.goto(srv.url)
    pg.wait_for_selector(".hero", timeout=8000)
    pg.wait_for_timeout(600)
    pg.screenshot(path=str(OUT / "home_before.png"))
    assert "0%" in pg.locator(".ring .mid b").inner_text(), "قبل أي نسخة لازم 0%"
    pg.click(".big")
    pg.wait_for_selector(".banner.good", timeout=15000)
    pg.wait_for_timeout(1400)
    assert "100%" in pg.locator(".ring .mid b").inner_text(), "بعد النسخة لازم 100%"
    pg.screenshot(path=str(OUT / "home_after.png"))
    # لعبة اتغيّرت ← تبقى "اتغيّرت"
    f = home / "AppData/EldenRing/ER0000.sl2"
    f.write_bytes(b"new progress")
    os.utime(f, (time.time() + 60,) * 2)
    pg.evaluate("api('scan', {})")
    pg.wait_for_timeout(1500)
    pg.evaluate("go('games')")
    pg.wait_for_timeout(700)
    assert pg.locator(".b-stale").count() >= 1, "المفروض لعبة تظهر 'اتغيّرت'"
    pg.screenshot(path=str(OUT / "games.png"))
    pg.evaluate("go('backups')")
    pg.wait_for_timeout(500)
    pg.screenshot(path=str(OUT / "backups.png"))
    pg.click("text=♻️ استرجع")
    pg.wait_for_selector(".modal .item", timeout=5000)
    pg.screenshot(path=str(OUT / "restore.png"))
    pg.click(".modal >> text=إلغاء")
    pg.evaluate("go('set')")
    pg.wait_for_timeout(500)
    pg.screenshot(path=str(OUT / "settings.png"))
    pg.set_viewport_size({"width": 700, "height": 800})
    pg.evaluate("go('home')")
    pg.wait_for_timeout(500)
    pg.screenshot(path=str(OUT / "narrow.png"))
    ctx = b.new_context()
    assert ctx.new_page().goto(f"http://127.0.0.1:{srv.port}/").status == 403
    assert ctx.request.get(f"http://127.0.0.1:{srv.port}/api/state").status == 401
    b.close()
srv.stop()
if errors:
    print("\n".join(errors))
    sys.exit(1)
print("UI check OK —", OUT)
