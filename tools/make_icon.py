"""بيولّد assets/icon.ico من نفس رسمة الـ tray (درع)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from saveguardian.tray import make_icon  # noqa: E402

os.makedirs("assets", exist_ok=True)
make_icon(256).save("assets/icon.ico", sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
print("assets/icon.ico")
