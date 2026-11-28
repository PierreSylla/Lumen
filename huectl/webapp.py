"""Vue web UI entry point: pywebview shell around huectl/webui_dist (the
Vue app, built by `npm run build` in webui/."""

import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import requests

# WebKitGTK's DMABUF renderer crashes on load (Wayland protocol error) on
# hybrid Intel+NVIDIA setups under Hyprland.
# Must be set before `webview` (and the GTK/WebKit libs it loads) import.
os.environ.setdefault("WEBKIT_DISABLE_DMABUF_RENDERER", "1")

import webview  # noqa: E402

from .bridge import (  # noqa: E402
    cert_fingerprint, discover_bridges, load_bridge, members, pinned_session, relocate_bridge,
)
from .config import CONFIG_PATH, APP_NAME, load_config, save_config  # noqa: E402
from .i18n import STRINGS  # noqa: E402
from . import entertainment, sync  # noqa: E402



if getattr(sys, "_MEIPASS", None):
    DIST_INDEX = Path(sys._MEIPASS) / "webui_dist" / "index.html"
else:
    DIST_INDEX = Path(__file__).resolve().parent / "webui_dist" / "index.html"

# Set by `npm run dev` workflow to point at the Vite dev server for hot-reload
# instead of the built dist/, e.g. LUMEN_WEBUI_DEV_URL=http://localhost:5173
DEV_SERVER_URL = os.environ.get("LUMEN_WEBUI_DEV_URL")


def _err(e):
    """Network failures collapse to one code the UI translates; anything else
    (the bridge's own error description, an HTTP status) is shown as-is."""
    if isinstance(e, requests.exceptions.SSLError):  # before ConnectionError, its parent
        return {"error": "cert_mismatch"}
    if isinstance(e, (requests.ConnectionError, requests.Timeout)):
        return {"error": "unreachable"}
    return {"error": str(e)}


class Api:
    """Methods exposed to the Vue app as window.pywebview.api.*"""

    def __init__(self):
        self._pair_state = {"status": "idle"}
        self._pair_lock = threading.Lock()

    def ping(self):
        return "pong"

    def get_strings(self):
        """Both full dictionaries, loaded once - switching language client
        side is then instant, no round trip needed (see huectl/i18n.py)."""
        return {"en": STRINGS["en"], "fr": STRINGS["fr"]}

    def get_config(self):
        """Sanitized config for the Setup page - never the secrets themselves."""
        cfg = load_config()
        return {
            "bridge_ip": cfg.get("bridge_ip"),
            "has_client_key": bool(cfg.get("client_key")),
            "columns": cfg.get("columns", 2),
            "language": cfg.get("language", "en"),
            "start_minimized": cfg.get("start_minimized", False),
            "sync_output": cfg.get("sync_output", ""),
            "sync_saturation": cfg.get("sync_saturation", 1.6),
            "sync_fps": cfg.get("sync_fps", 30),
            "sync_smoothing": cfg.get("sync_smoothing", 0.1),
            "sync_config_id": cfg.get("sync_config_id", ""),
            "sleep_off_group": cfg.get("sleep_off_group", ""),
        }

    def save_settings(self, patch):
        allowed = {"columns", "language", "start_minimized", "sync_output", "sync_saturation", "sync_fps",
                   "sync_smoothing", "sync_config_id", "sleep_off_group"}
        save_config({k: v for k, v in patch.items() if k in allowed})
        return {"ok": True}

    def set_bridge_ip(self, ip):
        """Change IP only - same physical bridge, keeps app_key/client_key
        (matches huectl/app.py's set_ip: a DHCP lease change, not a re-pair)."""
        save_config({"bridge_ip": ip})
        return {"ok": True}

    def disconnect(self):
        try:
            os.remove(CONFIG_PATH)
        except OSError:
            pass
        return {"ok": True}

    def discover_bridge(self):
        try:
            ips = discover_bridges()
            return {"ip": ips[0] if ips else None}
        except Exception as e:
            return {"error": str(e)}

    def start_pairing(self, ip):
        """Kicks off a background poll loop (mirrors huectl/workers.py's
        PairTask) and returns immediately; the Vue side polls pair_status()
        once a second for the live countdown, since a js_api call is a
        request/response round trip, not a stream."""
        with self._pair_lock:
            if self._pair_state.get("status") == "waiting":
                return {"error": "already_pairing"}
            self._pair_state = {"status": "waiting", "seconds_left": 30}
        threading.Thread(target=self._pair_worker, args=(ip,), daemon=True).start()
        return {"ok": True}

    def _pair_worker(self, ip):
        payload = {"devicetype": APP_NAME, "generateclientkey": True}
        try:
            pin = cert_fingerprint(ip)  # trust on first use: pinned from here on
        except OSError as e:
            with self._pair_lock:
                self._pair_state = {"status": "error", "message": str(e)}
            return
        session = pinned_session(pin)
        for i in range(30):
            try:
                r = session.post(f"https://{ip}/api", json=payload, timeout=5)
                res = r.json()
            except Exception as e:
                with self._pair_lock:
                    self._pair_state = {"status": "error", "message": str(e)}
                return
            if isinstance(res, list) and res:
                item = res[0]
                if "success" in item:
                    s = item["success"]
                    cfg = {"bridge_ip": ip, "app_key": s["username"], "client_key": s.get("clientkey"),
                           "bridge_cert_sha256": pin}
                    save_config(cfg)
                    with self._pair_lock:
                        self._pair_state = {"status": "success"}
                    return
                err = item.get("error", {})
                if str(err.get("type")) != "101":  # 101 = button not pressed yet
                    with self._pair_lock:
                        self._pair_state = {"status": "error", "message": err.get("description", "?")}
                    return
            with self._pair_lock:
                self._pair_state = {"status": "waiting", "seconds_left": 30 - i - 1}
            time.sleep(1)
        with self._pair_lock:
            self._pair_state = {"status": "error", "message": "Timed out waiting for the button press."}

    def pair_status(self):
        with self._pair_lock:
            return dict(self._pair_state)

    def get_snapshot(self):
        """Read-only bridge snapshot for the Vue store. Runs on pywebview's
        own worker thread (js_api calls are already off the UI thread), so no
        extra Task/QThread wrapping is needed here unlike the PySide6 GUI."""
        bridge = load_bridge()
        if bridge is None:
            return {"error": "not_configured"}
        try:
            return {"data": bridge.snapshot()}
        except Exception as e:
            return _err(e)

    def _write(self, fn):
        bridge = load_bridge()
        if bridge is None:
            return {"error": "not_configured"}
        try:
            fn(bridge)
            return {"ok": True}
        except Exception as e:
            return _err(e)

    def put_light(self, light_id, payload):
        """payload is a raw CLIP v2 body, e.g. {"on": {"on": true}} or
        {"color": {"xy": {"x": ..., "y": ...}}} - the Vue store builds it."""
        return self._write(lambda b: b.put("light", light_id, payload))

    def put_grouped_light(self, grouped_light_id, payload):
        return self._write(lambda b: b.put("grouped_light", grouped_light_id, payload))

    def recall_scene(self, scene_id, dynamic=False):
        action = "dynamic_palette" if dynamic else "active"
        return self._write(lambda b: b.put("scene", scene_id, {"recall": {"action": action}}))

    def save_group(self, kind, group_id, name, light_ids):
        if kind not in ("room", "zone"):
            return {"error": "invalid_kind"}
        bridge = load_bridge()
        if bridge is None:
            return {"error": "not_configured"}
        try:
            if kind == "room":
                lights_by_id = {light["id"]: light for light in bridge.get("light")}
                device_ids, seen = [], set()
                for lid in light_ids:
                    light = lights_by_id.get(lid)
                    if not light:
                        continue
                    device_id = light["owner"]["rid"]
                    if device_id not in seen:
                        seen.add(device_id)
                        device_ids.append(device_id)
                children = [{"rid": d, "rtype": "device"} for d in device_ids]
            else:
                children = [{"rid": lid, "rtype": "light"} for lid in light_ids]

            payload = {"metadata": {"name": name, "archetype": "other"}, "children": children}
            if group_id:
                bridge.put(kind, group_id, payload)
                return {"ok": True, "id": group_id}
            result = bridge.post(kind, payload)
            return {"ok": True, "id": result["data"][0]["rid"]}
        except Exception as e:
            return _err(e)

    def delete_group(self, kind, group_id):
        if kind not in ("room", "zone"):
            return {"error": "invalid_kind"}
        return self._write(lambda b: b.delete(kind, group_id))

    def save_scene(self, scene_id, name, group_id, group_kind):
        bridge = load_bridge()
        if bridge is None:
            return {"error": "not_configured"}
        try:
            lights = _lights_of_group(bridge, group_kind, group_id)
            payload = {"metadata": {"name": name}, "actions": [_light_to_action(light) for light in lights]}
            if scene_id:
                bridge.put("scene", scene_id, payload)
                return {"ok": True, "id": scene_id}
            payload["group"] = {"rid": group_id, "rtype": group_kind}
            result = bridge.post("scene", payload)
            return {"ok": True, "id": result["data"][0]["rid"]}
        except Exception as e:
            return _err(e)

    def delete_scene(self, scene_id):
        return self._write(lambda b: b.delete("scene", scene_id))

    def list_entertainment_configs(self):
        bridge = load_bridge()
        if bridge is None:
            return {"error": "not_configured"}
        try:
            configs = entertainment.list_configs(bridge)
            return {"data": [
                {"id": c["id"], "name": entertainment.config_name(c), "channels": entertainment.channel_count(c)}
                for c in configs
            ]}
        except Exception as e:
            return _err(e)

    def entertainment_layout(self, config_id=None):
        """Every lamp able to stream (entertainment service with renderer):
        its x and z in that area (x None = not a member), its width setting
        (see sync.channel_regions) and its device, for identify_lamp."""
        bridge = load_bridge()
        if bridge is None:
            return {"error": "not_configured"}
        try:
            names = {light["owner"]["rid"]: light["metadata"]["name"] for light in bridge.get("light")}
            config = entertainment.pick_config(bridge, config_id) if config_id else None
            pos = {loc["service"]["rid"]: (loc.get("positions") or [{}])[0]
                   for loc in (config or {}).get("locations", {}).get("service_locations", [])}
            widths = load_config().get("sync_widths", {})
            lamps = [{"service": e["id"], "device": e["owner"]["rid"], "name": names.get(e["owner"]["rid"], "?"),
                      "x": pos[e["id"]].get("x", 0.0) if e["id"] in pos else None,
                      "z": pos.get(e["id"], {}).get("z", 0.0), "width": widths.get(e["id"], "normal")}
                     for e in bridge.get("entertainment") if e.get("renderer")]
            return {"data": sorted(lamps, key=lambda lamp: lamp["name"].lower())}
        except Exception as e:
            return _err(e)

    def save_entertainment(self, config_id, name, members):
        """members: [{"service": entertainment service id, "x": -1..1, "z": -1..1,
        "width": "narrow"|"normal"|"full"}]. x and z go to the bridge (the
        official app sees them too); y (depth, unused by Lumen) is kept as the
        official app left it. width is Lumen's own, in config `sync_widths`."""
        bridge = load_bridge()
        if bridge is None:
            return {"error": "not_configured"}
        try:
            old = {}
            if config_id:
                config = entertainment.pick_config(bridge, config_id) or {}
                old = {loc["service"]["rid"]: (loc.get("positions") or [{}])[0]
                       for loc in config.get("locations", {}).get("service_locations", [])}
            locations = []
            for m in members:
                prev = old.get(m["service"], {})
                # ponytail: one position per lamp; a gradient strip's segments all share it
                locations.append({
                    "service": {"rid": m["service"], "rtype": "entertainment"},
                    "positions": [{"x": float(m["x"]), "y": prev.get("y", 0.0),
                                   "z": float(m.get("z", prev.get("z", 0.0)))}],
                })
            payload = {"metadata": {"name": name}, "locations": {"service_locations": locations}}
            if config_id:
                bridge.put("entertainment_configuration", config_id, payload)
            else:
                payload["configuration_type"] = "screen"
                config_id = bridge.post("entertainment_configuration", payload)["data"][0]["rid"]
            widths = dict(load_config().get("sync_widths", {}))
            for m in members:
                if m.get("width", "normal") == "normal":
                    widths.pop(m["service"], None)
                else:
                    widths[m["service"]] = m["width"]
            save_config({"sync_widths": widths})
            return {"ok": True, "id": config_id}
        except Exception as e:
            return _err(e)

    def identify_lamp(self, device_id):
        """The bridge's own identify: the lamp breathes once, then is back to
        its previous state by itself."""
        return self._write(lambda b: b.put("device", device_id, {"identify": {"action": "identify"}}))

    def delete_entertainment(self, config_id):
        return self._write(lambda b: b.delete("entertainment_configuration", config_id))

    def get_channel_names(self, config_id=None):
        bridge = load_bridge()
        if bridge is None:
            return {"error": "not_configured"}
        try:
            config = entertainment.pick_config(bridge, config_id)
            if config is None:
                return {"data": []}
            lights = bridge.get("light")
            devices = bridge.get("device")
            lights_by_owner = {}
            for light in lights:
                lights_by_owner.setdefault(light["owner"]["rid"], []).append(light)
            device_by_ent_service = {}
            for d in devices:
                for s in d.get("services", []):
                    if s["rtype"] == "entertainment":
                        device_by_ent_service[s["rid"]] = d["id"]

            names = []
            for ch in sorted(config.get("channels", []), key=lambda c: c["channel_id"]):
                name = "?"
                members = ch.get("members", [])
                if members:
                    device_id = device_by_ent_service.get(members[0]["service"]["rid"])
                    lamps = lights_by_owner.get(device_id, [])
                    if lamps:
                        name = lamps[0]["metadata"]["name"]
                names.append({"channel_id": ch["channel_id"], "name": name})
            return {"data": names}
        except Exception as e:
            return _err(e)

    def list_outputs(self):
        return {"data": [m["name"] for m in _hyprctl_monitors()]}

    def start_sync(self, output, saturation, fps, config_id=None, smoothing=0.1):
        return web_sync.start(output, saturation, fps, config_id, smoothing)

    def stop_sync(self):
        return web_sync.stop()

    def set_sync_output(self, output):
        web_sync.set_output(output)
        return {"ok": True}

    def set_sync_saturation(self, saturation):
        web_sync.set_saturation(saturation)
        return {"ok": True}

    def set_sync_smoothing(self, smoothing):
        web_sync.set_smoothing(smoothing)
        return {"ok": True}

    def sync_status(self):
        return web_sync.status()

    def sync_preview(self):
        return {"colors": web_sync.preview_colors()}


def _process_events(events):
    """Mirrors huectl/sse.py's process_events - duplicated rather than
    imported so hue-webui doesn't pull PySide6 into a Qt-less process just
    for this pure-Python parsing (sse.py's EventStream subclasses QThread)."""
    light_updates = []
    structural = False
    for ev in events:
        etype = ev.get("type")
        data = ev.get("data", [])
        if etype in ("add", "delete"):
            structural = True
        if etype == "update":
            for res in data:
                if res.get("type") == "light":
                    light_updates.append(res)
                elif res.get("type") == "zigbee_connectivity":
                    structural = True  # a lamp went (un)reachable -> reload
                elif res.get("type") in ("room", "zone", "scene") and \
                        res.keys() & {"metadata", "children", "actions", "status"}:
                    structural = True  # renamed / re-membered / re-captured / (de)activated
    return light_updates, structural


class WebSSE(threading.Thread):
    """Bridge event stream (SSE) for the web UI. Same protocol handling as
    huectl/sse.py's EventStream, as a plain daemon thread calling plain
    callbacks instead of a QThread emitting Qt signals - this process has no
    Qt event loop.

    Re-reads load_bridge() on every reconnect attempt instead of binding to a
    fixed Bridge at construction time, so it survives (and picks up) a
    disconnect/re-pair/change-IP happening in the same running process - the
    Setup page's job, this step - without needing to be torn down and
    recreated."""

    def __init__(self, on_update, on_change, on_status):
        super().__init__(daemon=True)
        self.on_update = on_update
        self.on_change = on_change
        self.on_status = on_status
        self._stop = False
        self._resp = None
        self._ok = None
        self._last_scan = float("-inf")

    def _status(self, ok, error=None):
        if ok != self._ok:  # only transitions, not every 1.5s retry
            self._ok = ok
            self.on_status(ok, error)

    def run(self):
        while not self._stop:
            bridge = load_bridge()
            if bridge is None:
                time.sleep(1.5)
                continue
            url = bridge.base + "/eventstream/clip/v2"
            headers = dict(bridge.headers)
            headers["Accept"] = "text/event-stream"
            # Only a failed connect means "bridge down": a quiet stream ending
            # on its read timeout is routine and just reconnects.
            try:
                self._resp = bridge.session.get(url, headers=headers, stream=True, timeout=(3, 90))
            except Exception as e:
                self._status(False, _err(e)["error"])
                self._follow_bridge()
            else:
                self._status(True)
                try:
                    self._read(self._resp)
                except Exception:
                    pass  # network hiccup / read timeout -> reconnect
            finally:
                self._close()
            if not self._stop:
                time.sleep(1.5)  # small backoff before reconnecting

    def _follow_bridge(self):
        """A bridge that stops answering may just have a new DHCP lease: look
        for it on the LAN (at most every 30s while it stays down). Once the
        config holds the new address, the next reconnect simply succeeds."""
        now = time.monotonic()
        if now - self._last_scan < 30:
            return
        self._last_scan = now
        ip = relocate_bridge()
        if ip:
            print(f"lumen: bridge moved to {ip}", file=sys.stderr)

    def _read(self, resp):
        buffer = []
        for raw in resp.iter_lines(decode_unicode=True):
            if self._stop:
                return
            line = raw if raw is not None else ""
            if line == "":  # blank line ends an SSE block
                if buffer:
                    self._dispatch("\n".join(buffer))
                    buffer = []
                continue
            if line.startswith(":"):  # comment / keep-alive
                continue
            if line.startswith("data:"):
                buffer.append(line[5:].lstrip())

    def _dispatch(self, payload):
        try:
            events = json.loads(payload)
        except ValueError:
            return
        lights, structural = _process_events(events)
        if lights:
            self.on_update(lights)
        if structural:
            self.on_change()

    def _close(self):
        try:
            if self._resp is not None:
                self._resp.close()
        except Exception:
            pass
        self._resp = None

    def stop(self):
        self._stop = True
        self._close()


def _lights_of_group(bridge, kind, group_id):
    group = next((g for g in bridge.get(kind) if g["id"] == group_id), None)
    return members(group, kind, bridge.get("light")) if group else []


def _group_overview(bridge):
    """Rooms then zones, each with its grouped_light, light ids and scenes:
    what the tray menu and the suspend hook need, fetched off the GTK loop."""
    lights, scenes = bridge.get("light"), bridge.get("scene")
    by_name = lambda r: r.get("metadata", {}).get("name", "?").lower()  # noqa: E731
    out = []
    for kind in ("room", "zone"):
        for g in sorted(bridge.get(kind), key=by_name):
            out.append({
                "id": g["id"],
                "kind": kind,
                "name": g.get("metadata", {}).get("name", "?"),
                "grouped_light": next((s["rid"] for s in g.get("services", [])
                                       if s["rtype"] == "grouped_light"), None),
                "lights": [light["id"] for light in members(g, kind, lights)],
                "scenes": [(s["metadata"]["name"], s["id"]) for s in sorted(scenes, key=by_name)
                           if s.get("group", {}).get("rid") == g["id"]],
            })
    return out


_overview = []  # last _group_overview(), shared by the tray and the suspend hook


def _light_to_action(light):
    """Mirrors huectl/color.py's light_to_action - duplicated rather than
    imported since color.py does `from PySide6.QtGui import QColor` at module
    level, which would pull PySide6 into this Qt-less process just to reuse
    ten lines of plain-dict logic."""
    action = {"on": {"on": bool(light.get("on", {}).get("on"))}}
    if light.get("dimming", {}).get("brightness") is not None:
        action["dimming"] = {"brightness": light["dimming"]["brightness"]}
    xy = light.get("color", {}).get("xy")
    ct = light.get("color_temperature", {}).get("mirek")
    if xy:
        action["color"] = {"xy": xy}
    elif ct:
        action["color_temperature"] = {"mirek": ct}
    return {"target": {"rid": light["id"], "rtype": "light"}, "action": action}


def _hyprctl_monitors():
    try:
        out = subprocess.run(["hyprctl", "monitors", "-j"], capture_output=True, timeout=3, check=True)
        return json.loads(out.stdout)
    except Exception:
        return []


def _default_output():
    """Best guess at the primary monitor. capture.py has no way to ask this 
    itself, so webapp.py resolves it via hyprctl instead. Picks the focused one, or the
    first, or None."""
    monitors = _hyprctl_monitors()
    if not monitors:
        return None
    focused = next((m for m in monitors if m.get("focused")), None)
    return (focused or monitors[0])["name"]


def _rgb_to_hex(rgb):
    r, g, b = rgb
    return f"#{r:02x}{g:02x}{b:02x}"


class _PreviewCapture(sync.ScreenCapture):
    """Same as sync.ScreenCapture, stashing each sampled frame's colours for
    the mapping card's live preview (sync_preview) - a thin subclass, not a
    change to sync.py/capture.py."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.last_colors = []

    def sample(self, n):
        colors = super().sample(n)
        self.last_colors = colors
        return colors


class WebSync:
    """Screen-sync session for the web UI: runs sync.run_stream in a daemon
    thread, using sync.py/entertainment.py/capture.py unmodified. Only one
    session at a time (a second bridge, one Entertainment stream at a time)."""

    def __init__(self):
        self._thread = None
        self._stop = threading.Event()
        self._source = None
        self._error = None
        self._running = False
        self._fps = 30
        self._lock = threading.Lock()

    def start(self, output, saturation, fps, config_id=None, smoothing=0.1):
        with self._lock:
            if self._running:
                return {"error": "already_running"}
            self._stop.clear()
            self._error = None
            self._fps = fps
            resolved_output = output or _default_output()
            self._source = _PreviewCapture(output=resolved_output, fps=fps, saturation=saturation,
                                           smoothing=smoothing)
            self._running = True
        threading.Thread(target=self._run, args=(config_id,), daemon=True).start()
        return {"ok": True}

    def _run(self, config_id):
        try:
            sync.run_stream(self._source, config_id=config_id, fps=self._fps,
                             should_run=lambda: not self._stop.is_set())
        except Exception as e:
            with self._lock:
                self._error = str(e)
        finally:
            with self._lock:
                self._running = False
                self._source = None

    def stop(self):
        self._stop.set()
        for _ in range(30):  # up to ~3s for the loop to notice and clean up
            with self._lock:
                if not self._running:
                    break
            time.sleep(0.1)
        return {"ok": True}

    def set_output(self, output):
        with self._lock:
            if self._source:
                self._source.set_output(output or _default_output())

    def set_saturation(self, saturation):
        with self._lock:
            if self._source:
                self._source.saturation = saturation

    def set_smoothing(self, smoothing):
        with self._lock:
            if self._source:
                self._source.smoothing = smoothing

    def status(self):
        with self._lock:
            return {"running": self._running, "error": self._error, "fps": self._fps}

    def preview_colors(self):
        with self._lock:
            if not self._source:
                return []
            return [_rgb_to_hex(c) for c in self._source.last_colors]


web_sync = WebSync()


def _run_js(window, script):
    window.run_js(script + "; 0")


def _push(window, payload):
    _run_js(window, f"window.__lumenSSE && window.__lumenSSE({json.dumps(payload)})")


def _start_sse(window, refresh_overview):
    """Runs in a background thread once the window is ready (webview.start's
    func/args). One WebSSE for the whole process lifetime: it idles (and
    retries) whenever there's no bridge configured yet, so this starts
    correctly even before first-run pairing completes. Its first connect is
    also what first fills the tray menu (and again after any outage)."""

    def on_change():
        _push(window, {"type": "change"})
        refresh_overview()

    def on_status(ok, error):
        _push(window, {"type": "status", "ok": ok, "error": error})
        if ok:
            refresh_overview()

    WebSSE(
        on_update=lambda lights: _push(window, {"type": "update", "lights": lights}),
        on_change=on_change,
        on_status=on_status,
    ).start()


LOCK_PATH = os.path.expanduser("~/.config/huectl/webapp.lock")


def _acquire_single_instance():
    """Best-effort single-instance guard: a PID file, checked with a signal-0
    kill (no-op, just tests whether the pid is alive). A second launch pokes
    the running instance with SIGUSR2 so it raises its window """
    try:
        with open(LOCK_PATH, encoding="utf-8") as f:
            pid = int(f.read().strip())
        os.kill(pid, 0)
    except (OSError, ValueError):
        pass  # no lock file, unreadable, or that pid is dead - safe to start
    else:
        try:
            os.kill(pid, signal.SIGUSR2)
        except OSError:
            pass
        return False
    os.makedirs(os.path.dirname(LOCK_PATH), exist_ok=True)
    with open(LOCK_PATH, "w", encoding="utf-8") as f:
        f.write(str(os.getpid()))
    return True


def _install_show_signal(window):
    from gi.repository import GLib, GLibUnix

    def raise_window():
        window.show()
        window.restore()
        return True

    GLibUnix.signal_add(GLib.PRIORITY_DEFAULT, signal.SIGUSR2, raise_window)


def _release_single_instance():
    try:
        os.remove(LOCK_PATH)
    except OSError:
        pass


def _tray_image():
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((13, 6, 51, 44), fill="#f0b429")  # bulb, matches AppMark.vue
    d.rounded_rectangle((23, 46, 41, 58), radius=3, fill="#8b909a")  # base
    return img


def _setup_tray(window, api):
    """pystray's AppIndicator backend shares the process's GTK/GLib main loop
    rather than running its own - run_detached() attaches to it instead of
    blocking, so this must run before webview.start() takes over that loop.

    Returns refresh(): re-fetches the rooms/zones/scenes the menu lists (and
    the suspend hook reads). It does network I/O - call it off the GTK loop."""
    import pystray

    quitting = threading.Event()

    def off_main(fn):
        return lambda icon, item: threading.Thread(
            target=fn, args=(icon, item), daemon=True
        ).start()

    def bridge_action(call):
        """Menu callback running `call()` off the GTK loop. Api methods return
        {"error": ...} rather than raise; the window may be hidden, so stderr
        is the only place left to say so."""
        def run(icon, item):
            try:
                err = (call() or {}).get("error")
            except Exception as e:
                err = e
            if err:
                print(f"lumen: tray action failed: {err}", file=sys.stderr)
        return off_main(run)

    def all_off():
        home = load_bridge().get("bridge_home")[0]  # every light the bridge has
        gl = next(s["rid"] for s in home["services"] if s["rtype"] == "grouped_light")
        return api.put_grouped_light(gl, {"on": {"on": False}})

    def group_menu(g):
        gl = g["grouped_light"]
        items = []
        if gl:
            items += [
                pystray.MenuItem("On", bridge_action(lambda: api.put_grouped_light(gl, {"on": {"on": True}}))),
                pystray.MenuItem("Off", bridge_action(lambda: api.put_grouped_light(gl, {"on": {"on": False}}))),
                pystray.Menu.SEPARATOR,
            ]
        items += [pystray.MenuItem(name, bridge_action(lambda sid=sid: api.recall_scene(sid)))
                  for name, sid in g["scenes"]]
        return pystray.Menu(*items)

    def menu_items():
        yield pystray.MenuItem("Open", off_main(on_open), default=True)
        yield pystray.Menu.SEPARATOR
        kind = None
        for g in _overview:
            if not g["grouped_light"] and not g["scenes"]:
                continue  # an empty room has nothing to offer
            if kind and g["kind"] != kind:
                yield pystray.Menu.SEPARATOR  # rooms | zones
            kind = g["kind"]
            yield pystray.MenuItem(g["name"], group_menu(g))
        if _overview:
            yield pystray.MenuItem("All off", bridge_action(all_off))
            yield pystray.Menu.SEPARATOR
        # pystray drops leading/trailing/doubled separators by itself
        yield pystray.MenuItem("Refresh", off_main(on_refresh))
        yield pystray.MenuItem("Settings", off_main(on_settings))
        yield pystray.MenuItem("Quit", off_main(on_quit))

    def refresh():
        bridge = load_bridge()
        if bridge is None:
            return
        try:
            _overview[:] = _group_overview(bridge)
        except Exception as e:
            print(f"lumen: tray refresh failed: {e}", file=sys.stderr)
            return
        icon.update_menu()  # pystray schedules this on the GTK loop itself

    def on_open(icon, item):
        window.show()
        window.restore()

    def on_refresh(icon, item):
        _run_js(window, "window.__lumenTrayRefresh && window.__lumenTrayRefresh()")
        refresh()

    def on_settings(icon, item):
        window.show()
        window.restore()
        _run_js(window, "window.__lumenTraySettings && window.__lumenTraySettings()")

    def on_quit(icon, item):
        quitting.set()
        web_sync.stop()
        icon.stop()
        _release_single_instance()
        window.destroy()

    def on_closing():

        if quitting.is_set():
            return True  # let the real close through (tray Quit)
        window.hide()
        return False  # cancel: minimize to tray instead of exiting

    window.events.closing += on_closing

    icon = pystray.Icon("lumen", _tray_image(), "Lumen", pystray.Menu(menu_items))
    icon.run_detached()
    return refresh


def _suspend_hooks():
    """Setup > "Lights off during suspend" (config `sleep_off_group`, a room
    or zone id): the lights of that group that were on go off right before
    the machine sleeps and come back after resume. Lights that were already
    off stay off."""
    was_on = []

    def on_sleep():
        target = load_config().get("sleep_off_group")
        group = next((g for g in _overview if g["id"] == target), None)
        bridge = load_bridge()
        if not group or not group["grouped_light"] or bridge is None:
            return
        # Two requests, no more: membership comes from the cached _overview,
        # because NetworkManager takes the network down on this same signal.
        on = {light["id"] for light in bridge.get("light") if light.get("on", {}).get("on")}
        was_on[:] = [lid for lid in group["lights"] if lid in on]
        if was_on:
            bridge.put("grouped_light", group["grouped_light"], {"on": {"on": False}})

    def on_resume():
        pending = list(was_on)
        was_on.clear()
        bridge = load_bridge()
        if not pending or bridge is None:
            return
        for _ in range(30):
            try:
                while pending:
                    try:
                        bridge.put("light", pending[0], {"on": {"on": True}})
                    except RuntimeError:
                        # The bridge answered but objected, e.g. "has communication
                        # issues, command may not have effect" for an unreachable
                        # lamp: nothing a retry fixes, move on to the next one.
                        pass
                    pending.pop(0)
                return
            except requests.RequestException:
                time.sleep(2)  # network not back up yet after resume
        print("lumen: gave up restoring lights after resume", file=sys.stderr)

    return on_sleep, on_resume


def main():
    url = DEV_SERVER_URL or str(DIST_INDEX)
    if not DEV_SERVER_URL and not DIST_INDEX.exists():
        sys.exit(
            f"{DIST_INDEX} not found - run `npm run build` in webui/, "
            "or set LUMEN_WEBUI_DEV_URL to a running `npm run dev` server."
        )
    if not _acquire_single_instance():
        sys.exit("Lumen is already running.")

    start_minimized = bool(load_config().get("start_minimized", False))
    api = Api()
    window = webview.create_window(
        "Lumen", url, width=560, height=720, js_api=api, hidden=start_minimized
    )
    refresh_overview = _setup_tray(window, api)
    _install_show_signal(window)
    try:
        from .suspend import SleepWatch
        sleep_watch = SleepWatch(*_suspend_hooks())  # noqa: F841 - held for the process lifetime
    except Exception as e:  # no system bus / no logind: the app works without it
        print(f"lumen: suspend hook unavailable: {e}", file=sys.stderr)
    try:
        webview.start(_start_sse, (window, refresh_overview))
    finally:
        _release_single_instance()


if __name__ == "__main__":
    main()
