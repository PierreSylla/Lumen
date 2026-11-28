"""save_config under concurrency and failure, on a temporary config file.

    python tests/test_config.py
"""
import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
from unittest import mock

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, ROOT)

from huectl import config  # noqa: E402


def in_temp_dir(fn):
    def run():
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "config.json")
            with mock.patch.object(config, "CONFIG_PATH", path):
                fn(d, path)
    run.__name__ = fn.__name__
    return run


@in_temp_dir
def test_new_file_is_private_and_keys_merge(d, path):
    config.save_config({"app_key": "secret", "client_key": "beef"})
    config.save_config({"language": "fr"})
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert config.load_config() == {"app_key": "secret", "client_key": "beef", "language": "fr"}
    assert [n for n in os.listdir(d) if n.endswith(".tmp")] == []


@in_temp_dir
def test_threads_lose_no_update(d, path):
    def writer(i):
        for j in range(25):
            config.save_config({f"t{i}_{j}": j})
    threads = [threading.Thread(target=writer, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(config.load_config()) == 8 * 25


@in_temp_dir
def test_processes_lose_no_update(d, path):
    code = (f"import sys; sys.path.insert(0, {ROOT!r}); from huectl import config; "
            f"config.CONFIG_PATH = {path!r}; "
            "[config.save_config({f'p{sys.argv[1]}_{j}': j}) for j in range(40)]")
    procs = [subprocess.Popen([sys.executable, "-c", code, str(i)]) for i in range(3)]
    assert all(p.wait() == 0 for p in procs)
    assert len(config.load_config()) == 3 * 40


@in_temp_dir
def test_failed_write_keeps_old_file(d, path):
    config.save_config({"app_key": "secret"})
    try:
        config.save_config({"bad": object()})  # not JSON-serializable
    except TypeError:
        pass
    assert config.load_config() == {"app_key": "secret"}
    assert [n for n in os.listdir(d) if n.endswith(".tmp")] == []


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
