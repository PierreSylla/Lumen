"""Live check: no tray action may block the GTK main loop.

pystray's menu callbacks fire on the process's own GTK/GLib main loop, and
pywebview's run_js posts to that loop and waits for it - so a handler calling
one directly deadlocks the app forever (tray dead, window unopenable, process
alive). Needs a real Wayland/X session; there is no headless substitute, the
bug lives entirely in the loop interaction.

    python tests/test_tray_nonblocking.py
"""
import os
import sys
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import webview  # noqa: E402  (huectl.webapp sets WEBKIT_* env first)

from huectl import webapp  # noqa: E402


def loop_alive(timeout=5):
    from gi.repository import GLib

    done = threading.Event()
    GLib.idle_add(lambda: (done.set(), False)[1])
    return done.wait(timeout)


def activate(icon, label):
    """Fire the real GTK 'activate' signal on a tray menu item."""
    from gi.repository import GLib

    def go():
        for item in icon._menu_handle.get_children():
            if label in item.get_children()[0].get_label():
                item.activate()
                return False
        raise AssertionError(f"no tray item {label!r}")

    GLib.idle_add(go)


def driver(window, icon):
    import webview.platforms.gtk as gtk_backend
    from gi.repository import GLib, Gdk

    def ok(msg):
        print("ok -", msg, flush=True)

    time.sleep(6)
    view = next(iter(gtk_backend.BrowserView.instances.values()))
    assert view.window.get_visible(), "window never appeared"
    ok("window shown")

    # close: minimizes to tray, does not exit
    GLib.idle_add(lambda: (view.window.emit("delete-event", Gdk.Event()), False)[1])
    time.sleep(2)
    assert not view.window.get_visible(), "close should hide to tray"
    assert loop_alive(), "closing to tray killed the main loop"
    ok("close hides to tray, loop alive")

    for label in ("Open", "Refresh", "Settings"):
        activate(icon, label)
        time.sleep(2)
        assert loop_alive(), f"tray {label!r} deadlocked the GTK main loop"
        assert view.window.get_visible() or label == "Refresh", f"tray {label!r} did not show the window"
        ok(f"tray {label!r}, loop alive")

    # a second `hue-webui` pokes SIGUSR2 at the running one
    GLib.idle_add(lambda: (view.window.hide(), False)[1])
    time.sleep(1)
    assert not view.window.get_visible()
    os.kill(os.getpid(), __import__("signal").SIGUSR2)
    time.sleep(2)
    assert view.window.get_visible(), "SIGUSR2 did not raise the window"
    ok("SIGUSR2 raises the window")

    print("PASS", flush=True)
    os._exit(0)


def main():
    if not webapp.DIST_INDEX.exists():
        sys.exit(f"{webapp.DIST_INDEX} not found - run `npm run build` in webui/ first.")
    window = webview.create_window(
        "Lumen (tray test)", str(webapp.DIST_INDEX), width=560, height=720, js_api=webapp.Api()
    )
    icon = webapp._setup_tray(window)
    webapp._install_show_signal(window)
    webview.start(driver, (window, icon))
    sys.exit("window closed before the checks finished")


if __name__ == "__main__":
    main()
