import sys
import threading

from saveguardian import instance, logs, window
from saveguardian.engine import Engine
from saveguardian.server import Server
from saveguardian.tray import Tray


def main():
    logs.setup()
    holder = {"proc": None}
    quit_evt = threading.Event()

    def show():
        srv = holder.get("srv")
        proc = holder["proc"]
        if srv and (proc is None or proc.poll() is not None):
            holder["proc"] = window.open_window(srv.url)

    if not instance.acquire(show):
        return
    engine = Engine()
    srv = Server(engine, on_quit=quit_evt.set)
    srv.start()
    holder["srv"] = srv
    tray = Tray(show, lambda: engine.start_backup(None), quit_evt.set)
    has_tray = tray.start()
    if has_tray:
        engine.notify = tray.notify
    threading.Thread(target=engine.loop, daemon=True).start()
    if not ("--minimized" in sys.argv and has_tray):
        show()
    if has_tray or holder["proc"] is None:
        quit_evt.wait()
    else:  # من غير tray: لما النافذة تتقفل البرنامج يقفل
        holder["proc"].wait()
    engine.stop.set()
    engine.wake.set()
    tray.stop()
    srv.stop()


if __name__ == "__main__":
    main()
