"""huectl/i18n.py: both languages complete, and every key the UI names exists.

A missing key fails silently at runtime (English fallback, or the raw key
on screen), so this is the only place it gets caught.

    python tests/test_i18n.py
"""
import os
import re
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)

from huectl.i18n import STRINGS  # noqa: E402

EN, FR = STRINGS["en"], STRINGS["fr"]
# t('key'), and keys handed to t() later: { labelKey: 'x' }, { key: 'ent_top' } (an
# underscore tells it from non-text keys like NavRail's page ids), ERROR_KEYS values
USES = re.compile(r"""\bt\(\s*'([a-z0-9_]+)'|\blabelKey:\s*'([a-z0-9_]+)'"""
                  r"""|\bkey:\s*'([a-z0-9]+_[a-z0-9_]+)'|:\s*'(err_[a-z0-9_]+)'""")


def ui_keys():
    keys = {}
    for folder, _dirs, files in os.walk(os.path.join(ROOT, "webui", "src")):
        for name in files:
            if name.endswith((".vue", ".js")):
                path = os.path.join(folder, name)
                for line in open(path, encoding="utf-8"):
                    if line.lstrip().startswith(("//", "/*", "*")):  # doc examples, not uses
                        continue
                    for m in USES.finditer(line):
                        keys.setdefault(next(g for g in m.groups() if g), path)
    return keys


def test_same_keys_in_both_languages():
    assert set(EN) == set(FR), {"only en": set(EN) - set(FR), "only fr": set(FR) - set(EN)}


def test_same_placeholders():
    fields = re.compile(r"\{(\w+)\}")
    for key in EN:
        assert set(fields.findall(EN[key])) == set(fields.findall(FR[key])), key


def test_every_key_the_ui_uses_exists():
    keys = ui_keys()
    assert len(keys) > 50, "the key scan found almost nothing - is the regex still right?"
    missing = {k: os.path.relpath(p, ROOT) for k, p in keys.items() if k not in EN}
    assert not missing, missing


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
