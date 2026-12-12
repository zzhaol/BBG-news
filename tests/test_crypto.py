import json
import shutil
import subprocess
from pathlib import Path

import pytest

from pipeline import crypto

PW = "correct horse battery staple 42"


def test_roundtrip_unicode():
    text = "FI WRAP — 長期金利 1.10% ↑"
    blob = crypto.encrypt(text, PW, iterations=1000)
    assert crypto.decrypt(blob, PW) == text
    assert "長期" not in json.dumps(blob)


def test_wrong_password_fails():
    blob = crypto.encrypt("x", PW, iterations=1000)
    with pytest.raises(Exception):
        crypto.decrypt(blob, PW + "!")


def test_short_password_rejected():
    with pytest.raises(ValueError):
        crypto.encrypt("x", "short")


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_browser_decrypt_compat(tmp_path):
    """The site's decrypt code (WebCrypto) must read what Python writes."""
    blob = crypto.encrypt("hello 日本 —", PW, iterations=1000)
    js = (Path(__file__).resolve().parent.parent / "site" / "assets" / "crypto.js").read_text()
    script = js + f"\ndecryptBlob({json.dumps(blob)}, {json.dumps(PW)}).then(t => console.log(t));"
    f = tmp_path / "t.mjs"
    f.write_text(script)
    out = subprocess.run(["node", str(f)], capture_output=True, text=True, timeout=60)
    assert out.stdout.strip() == "hello 日本 —", out.stderr
