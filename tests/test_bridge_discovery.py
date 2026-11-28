"""Live check of bridge discovery and relocation (new DHCP lease), read-only
against the real network; ~/.config/huectl/config.json is never written,
every case runs on a temporary config.

    python tests/test_bridge_discovery.py
"""
import json
import os
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from huectl import bridge as bridge_mod, config  # noqa: E402

REAL = config.load_config()
IP = REAL["bridge_ip"]
PIN = bridge_mod.cert_fingerprint(IP)


def with_config(cfg, fn):
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "config.json")
        with open(path, "w") as f:
            json.dump(cfg, f)
        with mock.patch.object(config, "CONFIG_PATH", path):
            return fn(), config.load_config()


def test_mdns_finds_the_bridge():
    assert IP in bridge_mod._mdns_bridges()
    assert IP in bridge_mod.discover_bridges()


def test_moved_bridge_is_followed():
    moved, cfg = with_config({"bridge_ip": "192.0.2.1", "app_key": "x", "bridge_cert_sha256": PIN},
                             bridge_mod.relocate_bridge)
    assert moved == IP and cfg["bridge_ip"] == IP


def test_other_certificate_is_never_adopted():
    moved, cfg = with_config({"bridge_ip": "192.0.2.1", "app_key": "x", "bridge_cert_sha256": "00" * 32},
                             bridge_mod.relocate_bridge)
    assert moved is None and cfg["bridge_ip"] == "192.0.2.1"


def test_nothing_to_do_when_address_is_right():
    moved, cfg = with_config({"bridge_ip": IP, "app_key": "x", "bridge_cert_sha256": PIN},
                             bridge_mod.relocate_bridge)
    assert moved is None and cfg["bridge_ip"] == IP


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
