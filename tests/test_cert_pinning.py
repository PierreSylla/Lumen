"""Live check of the bridge certificate pinning, read-only against the real
bridge from ~/.config/huectl/config.json (which is never written: the
migration case runs on a temporary copy).

    python tests/test_cert_pinning.py
"""
import json
import os
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import requests  # noqa: E402

from huectl import bridge as bridge_mod, config  # noqa: E402
from huectl.webapp import _err  # noqa: E402

cfg = config.load_config()
IP, KEY = cfg["bridge_ip"], cfg["app_key"]
PIN = bridge_mod.cert_fingerprint(IP)


def test_pinned_connection_works():
    assert bridge_mod.Bridge(IP, KEY, PIN).get("bridge")


def test_wrong_pin_is_refused():
    try:
        bridge_mod.Bridge(IP, KEY, "00" * 32).get("bridge")
    except requests.exceptions.SSLError as e:
        assert _err(e) == {"error": "cert_mismatch"}  # not "unreachable"
        return
    raise AssertionError("a wrong certificate fingerprint was accepted")


def test_old_config_gets_pinned_once():
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "config.json")
        with open(path, "w") as f:
            json.dump({"bridge_ip": IP, "app_key": KEY}, f)  # paired before pinning
        with mock.patch.object(config, "CONFIG_PATH", path):
            b = bridge_mod.load_bridge()
            assert b.get("bridge")
            assert config.load_config()["bridge_cert_sha256"] == PIN


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
