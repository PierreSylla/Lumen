"""Read/write the shared configuration (~/.config/huectl/config.json)."""

import contextlib
import fcntl
import json
import os
import tempfile

CONFIG_PATH = os.path.expanduser("~/.config/huectl/config.json")
APP_NAME = "huectl#hyprland"


def load_config():
    if not os.path.exists(CONFIG_PATH):
        return {}
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_config(cfg):
    """Merge `cfg` into the existing config.

    The read-modify-write runs under an flock, which serializes it across
    threads (UI sliders, the SSE thread, cert pinning) and processes (app and
    CLI) alike, so no update is lost. The new content goes to a temp file in
    the same directory - created 0600 by mkstemp, since it holds the DTLS
    client key - then replaces the old file atomically: a reader sees the old
    or the new config, never half of one.
    """
    folder = os.path.dirname(CONFIG_PATH)
    os.makedirs(folder, exist_ok=True)
    with open(CONFIG_PATH + ".lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        merged = load_config()
        merged.update(cfg)
        fd, tmp = tempfile.mkstemp(dir=folder, prefix=".config-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(merged, f, indent=2, ensure_ascii=False)
            os.replace(tmp, CONFIG_PATH)
        except BaseException:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(tmp)
            raise
