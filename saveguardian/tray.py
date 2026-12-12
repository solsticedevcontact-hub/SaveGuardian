"""أيقونة الـ System Tray + إشعارات ويندوز."""
from PIL import Image, ImageDraw

try:
    import pystray
except Exception:  # pragma: no cover
    pystray = None


def make_icon(size=256):
    s = size
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, s - 1, s - 1), s // 5, fill="#0d1020")
    pts = [(0.5, 0.12), (0.82, 0.24), (0.82, 0.52), (0.5, 0.88), (0.18, 0.52), (0.18, 0.24)]
    d.polygon([(x * s, y * s) for x, y in pts], fill="#7c5cff")
    inner = [(0.5, 0.2), (0.74, 0.29), (0.74, 0.5), (0.5, 0.79), (0.26, 0.5), (0.26, 0.29)]
    d.polygon([(x * s, y * s) for x, y in inner], fill="#12172b")
    d.line([(0.38 * s, 0.5 * s), (0.47 * s, 0.6 * s), (0.64 * s, 0.38 * s)], fill="#22e6a8", width=max(3, s // 14), joint="curve")
    return img


class Tray:
    available = pystray is not None

    def __init__(self, on_open, on_backup, on_quit):
        self.icon = None
        self.cbs = (on_open, on_backup, on_quit)

    def start(self):
        if not self.available:
            return False
        o, c, q = self.cbs
        menu = pystray.Menu(
            pystray.MenuItem("فتح Save Guardian", lambda *_: o(), default=True),
            pystray.MenuItem("احمي ألعابي دلوقتي", lambda *_: c()),
            pystray.MenuItem("خروج", lambda *_: q()),
        )
        try:
            self.icon = pystray.Icon("SaveGuardian", make_icon(64), "Save Guardian 🛡️", menu)
            self.icon.run_detached()
            return True
        except Exception:
            self.icon = None
            return False

    def notify(self, title, msg):
        try:
            if self.icon:
                self.icon.notify(msg, title)
        except Exception:
            pass

    def stop(self):
        try:
            if self.icon:
                self.icon.stop()
        except Exception:
            pass
