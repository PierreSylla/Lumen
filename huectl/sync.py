"""Screen-sync orchestrator (Entertainment streaming over DTLS).

This wires the pieces together: set the entertainment configuration to 'start',
open the DTLS stream, then push frames at a fixed frame rate from a color source.

A ColorSource yields one (r, g, b) per channel. Two are provided:
  - TestColorSource: a moving rainbow, to validate the pipeline end to end.
  - ScreenCapture: real ambilight, averaging screen regions mapped onto the
    Entertainment channel positions (see capture.py for the backends).

CLI:
    hue-sync --list            list entertainment configurations
    hue-sync                   ambilight from the screen
    hue-sync --test            stream the rainbow test pattern instead
    hue-sync --config <id>     choose a configuration
    hue-sync --output DP-2     capture one monitor rather than the desktop
    hue-sync --fps 40          frame rate (default 50)
"""

import sys
import time
import math
import argparse
import colorsys

from .config import load_config
from .bridge import load_bridge
from . import capture, entertainment, huestream
from .dtls_stream import HueDTLS


class ColorSource:
    def configure(self, config):
        """Called once with the entertainment configuration before streaming.

        Sources that map channels onto something (the screen, say) need the
        channel positions, which only run_stream knows.
        """

    def sample(self, n):
        """Return a list of n (r, g, b) tuples, 8-bit."""
        raise NotImplementedError

    def close(self):
        pass


class TestColorSource(ColorSource):
    """Moving rainbow across channels - proves the whole path lights up."""

    def __init__(self, speed=0.15):
        self.speed = speed
        self._t0 = time.monotonic()

    def sample(self, n):
        t = (time.monotonic() - self._t0) * self.speed
        out = []
        for i in range(max(1, n)):
            hue = (t + i / max(1, n)) % 1.0
            r, g, b = colorsys.hsv_to_rgb(hue, 1.0, 1.0)
            out.append((int(r * 255), int(g * 255), int(b * 255)))
        return out[:n]


def channel_regions(config, width, height, band=0.4, widths=None):
    """Screen box each Entertainment channel should follow, ordered by channel id.

    A channel's x (-1 left .. +1 right) maps straight onto a horizontal slice of
    the screen, which is exactly what ambilight needs. band is the fraction of
    screen width each channel averages, so neighbouring lamps overlap slightly
    instead of showing hard seams. y (depth) is ignored.

    z (height, -1 floor .. +1 ceiling): a lamp clearly above the screen follows
    the top `band` of the picture, one clearly below it the bottom; anything in
    between (most areas leave z at 0) averages the full height.

    widths: Lumen's per-lamp setting, keyed by entertainment service id -
    "narrow" halves the band, "full" averages the whole width. Lamps not in it
    keep the band, so no setting at all gives the original regions exactly.
    """
    widths = widths or {}
    services = {c["channel_id"]: ((c.get("members") or [{}])[0].get("service") or {}).get("rid")
                for c in config.get("channels", [])}
    regions = []
    for cid, x, _y, z in entertainment.channel_positions(config):
        span = widths.get(services.get(cid))
        if span == "full":
            x0, x1 = 0, width
        else:
            half = band / (4.0 if span == "narrow" else 2.0)
            centre = (x + 1.0) / 2.0
            x0 = int(round(max(0.0, centre - half) * width))
            x1 = int(round(min(1.0, centre + half) * width))
        if x1 <= x0:                      # never hand back an empty box
            x0 = min(x0, width - 1)
            x1 = x0 + 1
        rows = max(1, int(round(band * height)))
        y0, y1 = (0, rows) if z > 1 / 3 else (height - rows, height) if z < -1 / 3 else (0, height)
        regions.append((cid, (x0, y0, x1, y1)))
    return regions


class ScreenCapture(ColorSource):
    """Averages screen regions, one per Entertainment channel.

    The capture backend is picked at first sample so constructing this is cheap
    and cannot fail; a missing binary or a refused portal surfaces when
    streaming actually starts.
    """

    def __init__(self, regions=None, backend=None, output=None, fps=30,
                 saturation=1.6, gamma=1.0, smoothing=0.1,
                 width=capture.CAPTURE_W, height=capture.CAPTURE_H):
        self.regions = regions or []
        self.backend = backend
        self.output = output
        self.fps = fps
        self.saturation = saturation
        self.gamma = gamma
        self.smoothing = smoothing  # EMA time constant in seconds, 0 = raw
        self.width, self.height = width, height
        self._stream = None
        self._opened_for = None
        self._bars = (0, 0)
        self._ema = None
        self._ema_t = 0.0

    def configure(self, config):
        if not self.regions:
            self.regions = channel_regions(config, self.width, self.height,
                                           widths=load_config().get("sync_widths"))

    def set_output(self, output):
        """Retarget the capture while streaming.

        Only records the wish - a plain attribute write, so the UI thread never
        blocks. The sampling thread owns the capture process and swaps it on its
        next frame, which keeps the Hue stream up and the lamps from blinking.
        """
        self.output = output

    def _open(self):
        if self._stream is not None and self._opened_for != self.output:
            self._stream.close()
            self._stream = None
        if self._stream is None:
            self._opened_for = self.output
            self._stream = capture.open_stream(
                self.backend, self._opened_for, self.fps, self.width, self.height)
        return self._stream

    def sample(self, n):
        stream = self._open()
        buf = stream.latest()
        # Letterboxed film: average the picture only, not the black bars, or
        # every lamp runs a quarter too dark. Regions are laid out on the full
        # frame and squeezed into the picture, so "top" means top of the film.
        top, bottom = self._bars = capture.letterbox(
            buf, self.width, self.height, stream.bpp, self._bars)
        picture = self.height - top - bottom

        def fit(y):
            return top + y * picture // self.height

        out = [capture.punch(
                   capture.region_average(buf, self.width, stream.bpp,
                                          (x0, fit(y0), x1, max(fit(y1), fit(y0) + 1))),
                   self.saturation, self.gamma)
               for _cid, (x0, y0, x1, y1) in self.regions[:n]]
        out = self._smooth(out)
        while len(out) < n:               # more channels than mapped regions
            out.append(out[-1] if out else (0, 0, 0))
        return out

    def _smooth(self, colors):
        """Exponential moving average over time, so a hard cut fades over
        ~`smoothing` seconds instead of strobing the room. Time-based rather
        than per-frame, so it feels the same at any frame rate."""
        now = time.monotonic()
        if self.smoothing <= 0 or self._ema is None or len(self._ema) != len(colors):
            self._ema = [tuple(map(float, c)) for c in colors]
        else:
            a = 1.0 - math.exp(-(now - self._ema_t) / self.smoothing)
            self._ema = [tuple(p + (c - p) * a for p, c in zip(prev, cur))
                         for prev, cur in zip(self._ema, colors)]
        self._ema_t = now
        return [tuple(int(round(v)) for v in c) for c in self._ema]

    def close(self):
        if self._stream is not None:
            self._stream.close()
            self._stream = None
        self._opened_for = None


def run_stream(source, config_id=None, fps=50, should_run=None):
    """Start streaming until should_run() returns False (or Ctrl-C).

    should_run: optional callable returning True while streaming should continue.
    Returns None. Raises on setup errors (no config, missing key, etc.).
    """
    cfg = load_config()
    ip, app_key = cfg.get("bridge_ip"), cfg.get("app_key")
    client_key = cfg.get("client_key")
    if not ip or not app_key:
        raise RuntimeError("bridge not paired - run the app or `hue auth` first")
    if not client_key:
        raise RuntimeError("no client_key in config - re-pair the bridge "
                           "(it is created at pairing and needed for streaming)")

    bridge = load_bridge()  # certificate-pinned, see bridge.py
    config = entertainment.pick_config(bridge, config_id)
    if config is None:
        raise RuntimeError("no entertainment area found - create one on "
                           "Lumen's Sync page (or in the Hue app)")
    channels = entertainment.channel_ids(config)
    if not channels:
        raise RuntimeError("the entertainment area has no channels")

    source.configure(config)
    entertainment.start(bridge, config["id"])
    dtls = HueDTLS(ip, app_key, client_key)
    period = 1.0 / max(1, fps)
    seq = 0
    try:
        dtls.connect()
        while should_run is None or should_run():
            colors = source.sample(len(channels))
            frame = huestream.build_rgb_frame(config["id"], zip(channels, colors), seq)
            dtls.send(frame)
            seq = (seq + 1) & 0xFF
            time.sleep(period)
    finally:
        dtls.close()
        source.close()
        try:
            entertainment.stop(bridge, config["id"])
        except Exception:  # noqa: BLE001
            pass


def _list_configs():
    bridge = load_bridge()
    if bridge is None:
        print("bridge not paired.", file=sys.stderr)
        return 1
    configs = entertainment.list_configs(bridge)
    if not configs:
        print("no entertainment area - create one on Lumen's Sync page (or in the Hue app).")
        return 0
    for c in configs:
        print(f"{c['id']}  {entertainment.config_name(c):<24} "
              f"{entertainment.channel_count(c)} channels")
    return 0


def main():
    p = argparse.ArgumentParser(prog="hue-sync",
                                description="Philips Hue screen sync (Entertainment)")
    p.add_argument("--list", action="store_true", help="list entertainment areas")
    p.add_argument("--config", help="entertainment configuration id")
    p.add_argument("--fps", type=int, default=50, help="frame rate (default 50)")
    p.add_argument("--test", action="store_true",
                   help="stream the rainbow test pattern instead of the screen")
    p.add_argument("--output", help="monitor to capture (e.g. DP-2)")
    p.add_argument("--backend", choices=sorted(capture.BACKENDS) + ["portal"],
                   help="force a capture backend")
    p.add_argument("--saturation", type=float, default=1.6,
                   help="color boost, screen averages look washed out (default 1.6)")
    p.add_argument("--gamma", type=float, default=1.0,
                   help="above 1 darkens dim scenes (default 1.0)")
    p.add_argument("--smoothing", type=float, default=0.1,
                   help="seconds a colour change takes to settle, 0 = raw (default 0.1)")
    args = p.parse_args()

    if args.list:
        return _list_configs()

    try:
        if args.test:
            print("Streaming test pattern - press Ctrl-C to stop.")
            source = TestColorSource()
        else:
            print("Ambilight from the screen - press Ctrl-C to stop.")
            source = ScreenCapture(backend=args.backend, output=args.output,
                                   fps=args.fps, saturation=args.saturation,
                                   gamma=args.gamma, smoothing=args.smoothing)
        run_stream(source, config_id=args.config, fps=args.fps)
    except KeyboardInterrupt:
        print("\nstopped.")
        return 0
    except Exception as e:  # noqa: BLE001
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
