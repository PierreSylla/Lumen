"""Python <-> JS colour parity (needs node).

cli.py's hex_to_xy and webui/src/lib/huecolor.js are two independent copies
of the same sRGB maths: a colour picked in either must reach the lamp as the
same xy, and the UI must draw what the lamp shows. huecolor.js also promises
to match the old huectl/color.py exactly - removed with the Qt GUI, copied
verbatim below as the reference - including int() truncation, not rounding,
in the final byte (a Math.round there was once silently off by one).

    python tests/test_color_parity.py
"""
import itertools
import json
import os
import subprocess
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)

from huectl.cli import hex_to_xy  # noqa: E402

HUECOLOR = "file://" + os.path.join(ROOT, "webui", "src", "lib", "huecolor.js")


# -- reference: huectl/color.py (removed in 629888e), QColor -> tuple --------
def ref_xy_to_rgb(x, y, bri=100):
    if y <= 0:
        return (255, 255, 255)
    Y = 1.0
    X = (Y / y) * x
    Z = (Y / y) * (1.0 - x - y)
    r = 3.2406 * X - 1.5372 * Y - 0.4986 * Z
    g = -0.9689 * X + 1.8758 * Y + 0.0415 * Z
    b = 0.0557 * X - 0.2040 * Y + 1.0570 * Z
    r, g, b = max(0.0, r), max(0.0, g), max(0.0, b)
    m = max(r, g, b) or 1.0
    r, g, b = r / m, g / m, b / m

    def gm(c):
        return 1.055 * (c ** (1 / 2.4)) - 0.055 if c > 0.0031308 else 12.92 * c
    f = max(0.25, (bri or 100) / 100.0)
    return (int(gm(r) * 255 * f), int(gm(g) * 255 * f), int(gm(b) * 255 * f))


def ref_mirek_to_rgb(mirek, bri=100):
    m = max(153, min(500, mirek or 366))
    tt = (m - 153) / (500 - 153)
    cool, warm = (200, 220, 255), (255, 165, 70)
    f = max(0.3, (bri or 100) / 100.0)
    rgb = [int((cool[i] + (warm[i] - cool[i]) * tt) * f) for i in range(3)]
    return tuple(min(255, c) for c in rgb)
# ---------------------------------------------------------------------------


def hexstr(rgb):
    return "#%02x%02x%02x" % tuple(min(255, max(0, c)) for c in rgb)


def js(calls):
    """Evaluate huecolor.js in node: calls = [[function name, *args], ...]."""
    script = (f"import * as c from {json.dumps(HUECOLOR)}\n"
              "const calls = JSON.parse(process.argv[1])\n"
              "console.log(JSON.stringify(calls.map(([fn, ...args]) => c[fn](...args))))")
    out = subprocess.run(["node", "--input-type=module", "-e", script, json.dumps(calls)],
                         capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


def test_rgb_to_xy_matches_the_cli():
    colors = list(itertools.product((0, 37, 128, 200, 255), repeat=3))
    got = js([["rgbToXy", *c] for c in colors])
    for c, (x, y) in zip(colors, got):
        px, py = hex_to_xy(hexstr(c))  # rounded to 4 decimals
        assert abs(x - px) <= 5e-5 and abs(y - py) <= 5e-5, (c, (x, y), (px, py))


def test_xy_to_hex_matches_the_reference():
    cases = [(x, y, bri) for x in (0.15, 0.3127, 0.45, 0.6, 0.7) for y in (0.06, 0.2, 0.329, 0.4, 0.55)
             if x + y < 1 for bri in (100, 60, 25, 10, 0)] + [(0.3, 0.0, 100), (0.3, -0.1, 50)]
    got = js([["xyToHex", *c] for c in cases])
    for c, h in zip(cases, got):
        assert h == hexstr(ref_xy_to_rgb(*c)), (c, h, hexstr(ref_xy_to_rgb(*c)))


def test_mirek_to_hex_matches_the_reference():
    cases = [(m, bri) for m in [0, *range(100, 560, 7)] for bri in (100, 50, 30, 10)]
    got = js([["mirekToHex", *c] for c in cases])
    for c, h in zip(cases, got):
        assert h == hexstr(ref_mirek_to_rgb(*c)), (c, h, hexstr(ref_mirek_to_rgb(*c)))


def test_cli_colour_comes_back_in_the_ui():
    """`hue color X #hex` writes hex_to_xy(#hex); the UI then draws xyToHex(xy).
    For colours at full brightness (one channel at 255 - xy carries no
    luminance) the two must agree: that is the matched pair."""
    picks = ["#ff0000", "#00ff00", "#0000ff", "#ffffff", "#ff8800", "#88ff00", "#00ffaa",
             "#ff00ff", "#ffd68c", "#c8dcff", "#ff3300", "#4b8bff", "#ffee00", "#9900ff"]
    got = js([["xyToHex", *hex_to_xy(p), 100] for p in picks])
    for p, h in zip(picks, got):
        want = [int(p[i:i + 2], 16) for i in (1, 3, 5)]
        back = [int(h[i:i + 2], 16) for i in (1, 3, 5)]
        assert max(abs(a - b) for a, b in zip(want, back)) <= 2, (p, h)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
