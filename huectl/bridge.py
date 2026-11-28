"""Access to the Philips Hue bridge via the local CLIP v2 API.

TLS: the bridge's certificate is signed by Signify's private "root-bridge"
CA, which no system trust store carries. Instead of a CA chain, every
connection must present the exact certificate whose SHA-256 was saved at
pairing (config `bridge_cert_sha256`) - trust on first use, then pinned.
"""

import hashlib
import shutil
import ssl
import subprocess

import requests
import urllib3
from requests.adapters import HTTPAdapter

from .config import load_config, save_config

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


def cert_fingerprint(ip, timeout=5):
    """SHA-256 (hex) of the certificate the bridge presents right now."""
    pem = ssl.get_server_certificate((ip, 443), timeout=timeout)
    return hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem)).hexdigest()


class _Pinned(HTTPAdapter):
    def __init__(self, fingerprint):
        self.fingerprint = fingerprint
        super().__init__()

    def init_poolmanager(self, *args, **kwargs):
        kwargs["assert_fingerprint"] = self.fingerprint
        super().init_poolmanager(*args, **kwargs)


def pinned_session(fingerprint):
    """A requests.Session that only talks to the certificate `fingerprint`
    (a mismatch raises requests.exceptions.SSLError). None = unpinned, the
    pre-pinning behaviour, only used while a pin can't be read yet."""
    s = requests.Session()
    s.verify = False  # the CA check is replaced by the fingerprint check
    if fingerprint:
        s.mount("https://", _Pinned(fingerprint))
    return s


class Bridge:
    def __init__(self, ip, app_key, cert_sha256=None):
        self.base = f"https://{ip}"
        self.headers = {"hue-application-key": app_key}
        self.session = pinned_session(cert_sha256)

    def _req(self, method, path, payload=None):
        r = self.session.request(method, self.base + path, headers=self.headers,
                                 json=payload, timeout=(3, 10))  # (connect, read): a LAN connect is ms
        # A 4xx carries the bridge's own explanation in `errors`; read it
        # before raise_for_status() swaps it for a bare "400 Client Error".
        try:
            data = r.json() if r.text else {}
        except ValueError:
            data = {}
        errs = data.get("errors") if isinstance(data, dict) else None
        if errs:
            raise RuntimeError("; ".join(e.get("description", "") for e in errs))
        r.raise_for_status()
        return data

    def get(self, rtype):
        return self._req("GET", f"/clip/v2/resource/{rtype}").get("data", [])

    def put(self, rtype, rid, payload):
        return self._req("PUT", f"/clip/v2/resource/{rtype}/{rid}", payload)

    def post(self, rtype, payload):
        return self._req("POST", f"/clip/v2/resource/{rtype}", payload)

    def delete(self, rtype, rid):
        return self._req("DELETE", f"/clip/v2/resource/{rtype}/{rid}")

    def snapshot(self):
        # devices are needed to edit rooms (a room holds devices, not lights);
        # zigbee_connectivity (keyed by device) tells which lamps are unreachable
        return {"light": self.get("light"), "room": self.get("room"),
                "zone": self.get("zone"), "scene": self.get("scene"),
                "device": self.get("device"),
                "zigbee_connectivity": self.get("zigbee_connectivity")}


def members(group, kind, lights):
    """Lights of a room or zone: a room's children are devices (matched via
    each light's owner.rid), a zone's children are lights directly."""
    if kind == "zone":
        ids = {c["rid"] for c in group.get("children", []) if c["rtype"] == "light"}
        return [light for light in lights if light["id"] in ids]
    ids = {c["rid"] for c in group.get("children", []) if c["rtype"] == "device"}
    return [light for light in lights if light.get("owner", {}).get("rid") in ids]


def _mdns_bridges():
    """IPv4 of the bridges advertising _hue._tcp on the LAN, via avahi-browse
    (a system binary, like the rest of the project; ~1s). [] without avahi."""
    if not shutil.which("avahi-browse"):
        return []
    try:
        out = subprocess.run(["avahi-browse", "-rpt", "_hue._tcp"],
                             capture_output=True, text=True, timeout=5).stdout
    except subprocess.TimeoutExpired:
        return []
    ips = []
    for line in out.splitlines():
        # =;iface;IPv4;name;_hue._tcp;local;host;address;port;"bridgeid=..." ...
        f = line.split(";")
        if len(f) > 7 and f[0] == "=" and f[2] == "IPv4" and f[7] not in ips:
            ips.append(f[7])
    return ips


def discover_bridges():
    """Bridges on the network: mDNS first (local, no cloud), the Philips
    discovery service as fallback (needs internet, heavily rate-limited)."""
    ips = _mdns_bridges()
    if ips:
        return ips
    r = requests.get("https://discovery.meethue.com", timeout=8)
    r.raise_for_status()
    return [b["internalipaddress"] for b in r.json()]


def relocate_bridge():
    """The paired bridge may have moved (DHCP lease change): if it now
    answers at another address, save that address and return it, else None.
    Only an exact match of the pinned certificate counts, so nothing else on
    the network can take its place. mDNS only - this runs on every outage."""
    cfg = load_config()
    pin = cfg.get("bridge_cert_sha256")
    if not pin:
        return None
    for ip in _mdns_bridges():
        if ip == cfg.get("bridge_ip"):
            continue
        try:
            if cert_fingerprint(ip, timeout=3) == pin:
                save_config({"bridge_ip": ip})
                return ip
        except OSError:
            pass
    return None


def load_bridge():
    cfg = load_config()
    if not cfg.get("bridge_ip") or not cfg.get("app_key"):
        return None
    pin = cfg.get("bridge_cert_sha256")
    if not pin:
        # Paired before pinning existed: trust the certificate seen now, once.
        # Bridge unreachable -> stay unpinned for this call and retry next time.
        try:
            pin = cert_fingerprint(cfg["bridge_ip"])
            save_config({"bridge_cert_sha256": pin})
        except OSError:
            pin = None
    return Bridge(cfg["bridge_ip"], cfg["app_key"], pin)
