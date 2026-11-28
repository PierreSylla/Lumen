import os
import sys
import threading

from gi.repository import Gio, GLib

BUS_NAME = "org.freedesktop.login1"
OBJ_PATH = "/org/freedesktop/login1"
IFACE = "org.freedesktop.login1.Manager"


class SleepWatch:
    def __init__(self, on_sleep, on_resume):
        self.on_sleep = on_sleep
        self.on_resume = on_resume
        self.fd = None
        self.conn = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
        # Subscribed from the main thread, so the callback fires on the GTK
        # main loop: it only hands off to a worker thread, never blocks there.
        self.conn.signal_subscribe(BUS_NAME, IFACE, "PrepareForSleep", OBJ_PATH, None,
                                   Gio.DBusSignalFlags.NONE, self._on_signal)
        self._inhibit()

    def _inhibit(self):
        reply, fd_list = self.conn.call_with_unix_fd_list_sync(
            BUS_NAME, OBJ_PATH, IFACE, "Inhibit",
            GLib.Variant("(ssss)", ("sleep", "Lumen", "Turn lights off before suspend", "delay")),
            GLib.VariantType("(h)"), Gio.DBusCallFlags.NONE, -1, None, None)
        # steal_fds: we must own the only copy, or closing ours won't release the lock
        self.fd = fd_list.steal_fds()[reply.unpack()[0]]

    def _release(self):
        if self.fd is not None:
            os.close(self.fd)  # logind goes ahead with the suspend
            self.fd = None

    def _on_signal(self, _conn, _sender, _path, _iface, _signal, params, *_):
        going_down = params.unpack()[0]
        threading.Thread(target=self._sleep if going_down else self._resume, daemon=True).start()

    def _sleep(self):
        try:
            self.on_sleep()
        except Exception as e:
            print(f"lumen: suspend hook failed: {e}", file=sys.stderr)
        finally:
            self._release()

    def _resume(self):
        try:
            self._inhibit()  # re-arm for the next suspend
        except GLib.Error as e:
            print(f"lumen: could not re-take the sleep inhibitor: {e}", file=sys.stderr)
        try:
            self.on_resume()
        except Exception as e:
            print(f"lumen: resume hook failed: {e}", file=sys.stderr)
