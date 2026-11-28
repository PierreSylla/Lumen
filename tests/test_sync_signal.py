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


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
