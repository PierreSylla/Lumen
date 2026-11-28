"""Live, read-only check of `hue status` against the real bridge.

    python tests/test_cli_status.py
"""
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from huectl.bridge import load_bridge  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")


def hue(*args):
    out = subprocess.run([sys.executable, "-m", "huectl.cli", *args], cwd=ROOT,
                         capture_output=True, text=True, check=True)
    return out.stdout.strip()


def test_waybar_json():
    data = json.loads(hue("status", "--json"))
    assert data.keys() == {"text", "alt", "class", "percentage", "tooltip"}
    assert data["alt"] == data["class"] in ("on", "off")
    assert data["text"] == (f"{data['percentage']}%" if data["class"] == "on" else "off")


def test_unreachable_lamps_read_as_off():
    b = load_bridge()
    down = {z["owner"]["rid"] for z in b.get("zigbee_connectivity") if z["status"] != "connected"}
    for light in b.get("light"):
        if light["owner"]["rid"] in down:  # may still say on=true on the bridge
            name = light["metadata"]["name"]
            assert hue("status", name) == f"{name}: off", name


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
