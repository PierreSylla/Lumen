"""Letterbox detection and colour smoothing on synthetic frames.

    python tests/test_sync_signal.py
"""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from huectl import capture, sync  # noqa: E402

W, H, BPP = 64, 36, 4


def frame(rows):
    """rows: one (r, g, b) per line, top to bottom."""
    return b"".join(bytes([r, g, b, 0]) * W for r, g, b in rows)


def test_letterbox():
    film = [(0, 0, 0)] * 5 + [(200, 120, 40)] * 26 + [(0, 0, 0)] * 5
    assert capture.letterbox(frame(film), W, H, BPP) == (5, 5)

    full = [(90, 90, 90)] * H
    assert capture.letterbox(frame(full), W, H, BPP) == (0, 0)

    # fade to black: keep the last known bars rather than guessing
    assert capture.letterbox(frame([(0, 0, 0)] * H), W, H, BPP, previous=(5, 5)) == (5, 5)

    # one bright line in a dark scene: bars capped at a quarter of the height
    lone = [(0, 0, 0)] * 18 + [(255, 255, 255)] + [(0, 0, 0)] * 17
    assert capture.letterbox(frame(lone), W, H, BPP) == (9, 9)


class FakeStream:
    bpp = BPP

    def __init__(self, buf):
        self.buf = buf

    def latest(self):
        return self.buf


def capture_on(buf, **kw):
    sc = sync.ScreenCapture(regions=[(0, (0, 0, W, H))], saturation=1.0, **kw)
    sc._stream, sc._opened_for = FakeStream(buf), None
    return sc


def test_bars_excluded_from_average():
    film = [(0, 0, 0)] * 5 + [(200, 100, 50)] * 26 + [(0, 0, 0)] * 5
    assert capture_on(frame(film), smoothing=0).sample(1) == [(200, 100, 50)]


def test_smoothing():
    red, blue = frame([(255, 0, 0)] * H), frame([(0, 0, 255)] * H)

    raw = capture_on(red, smoothing=0)
    raw.sample(1)
    raw._stream.buf = blue
    assert raw.sample(1) == [(0, 0, 255)]  # 0 = follow the screen exactly

    sc = capture_on(red, smoothing=0.2)
    assert sc.sample(1) == [(255, 0, 0)]  # first frame is taken as-is
    sc._stream.buf = blue
    time.sleep(0.05)
    r, _g, b = sc.sample(1)[0]
    assert 150 < r < 255 and 0 < b < 100, (r, b)  # a cut moves only part of the way
    time.sleep(0.6)
    r, _g, b = sc.sample(1)[0]
    assert r < 20 and b > 235, (r, b)  # ...and settles after a few time constants


def area(*lamps):
    """lamps: (channel_id, x, z, service id)."""
    return {"channels": [{"channel_id": cid, "position": {"x": x, "y": 0.0, "z": z},
                          "members": [{"service": {"rid": sid, "rtype": "entertainment"}}]}
                         for cid, x, z, sid in lamps]}


def legacy_regions(config, width, height, band=0.4):
    """channel_regions as it was before per-lamp height/width, verbatim."""
    regions = []
    half = band / 2.0
    for c in sorted(config["channels"], key=lambda c: c["channel_id"]):
        centre = (c["position"]["x"] + 1.0) / 2.0
        x0 = int(round(max(0.0, centre - half) * width))
        x1 = int(round(min(1.0, centre + half) * width))
        if x1 <= x0:
            x0 = min(x0, width - 1)
            x1 = x0 + 1
        regions.append((c["channel_id"], (x0, 0, x1, height)))
    return regions


def test_no_setting_keeps_original_regions():
    cfg = area((3, 0.29352, 0.0, "s3"), (0, -1.0, 0.0, "s0"), (2, -0.57353, 0.2, "s2"),
               (1, 1.0, -0.3, "s1"), (4, 0.0, 0.0, "s4"))
    for w, h in ((64, 36), (63, 35), (1, 1)):
        assert sync.channel_regions(cfg, w, h) == legacy_regions(cfg, w, h), (w, h)


def test_height_and_width():
    cfg = area((0, 0.0, 1.0, "top"), (1, 0.0, -1.0, "bottom"), (2, -1.0, 0.0, "narrow"),
               (3, 0.5, 0.0, "full"))
    r = dict(sync.channel_regions(cfg, W, H, widths={"narrow": "narrow", "full": "full"}))
    assert r[0] == (19, 0, 45, 14) and r[1] == (19, 22, 45, 36)  # top / bottom 40%
    assert r[2] == (0, 0, 6, H)  # half the band, against the left edge
    assert r[3] == (0, 0, W, H)  # x ignored


def test_top_and_bottom_follow_the_film_not_the_bars():
    bars, film = [(0, 0, 0)] * 5, [(255, 0, 0)] * 13 + [(0, 0, 255)] * 13
    cfg = area((0, 0.0, 1.0, "a"), (1, 0.0, -1.0, "b"), (2, 0.0, 0.0, "c"))
    sc = capture_on(frame(bars + film + bars), smoothing=0)
    sc.regions = sync.channel_regions(cfg, W, H)
    top, bottom, whole = sc.sample(3)
    assert top == (255, 0, 0) and bottom == (0, 0, 255), (top, bottom)
    assert whole == (127, 0, 127), whole


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
