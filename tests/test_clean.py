from pathlib import Path

import pytest

from pipeline.clean import domain_allowed, parse_raw_email, sender_domain

FIX = Path(__file__).parent / "fixtures"
REAL = sorted(p for p in FIX.glob("*.eml") if not p.name.startswith("synthetic_"))


def load(name):
    return parse_raw_email((FIX / name).read_bytes(), gmail_id="x")


def test_english_cleaning():
    n = load("synthetic_en.eml")
    t = n.body_text
    assert "Treasuries rallied" in t and "30-year auction" in t
    assert "[Fed officials split on pace](https://links.example.com/s/c/abc123?x=1)" in t
    for junk in ("Preheader", "pixel.gif", "Unsubscribe", "Privacy Policy", "731 Lexington", "View in browser", "color:red", "Share"):
        assert junk not in t, junk
    assert n.links == ["https://links.example.com/s/c/abc123?x=1"]


def test_japanese_iso2022():
    n = load("synthetic_ja_iso2022.eml")
    assert n.subject == "ブルームバーグ 朝のニュース"
    assert "日銀は金融政策決定会合で政策金利を据え置いた。長期金利は1.10%に上昇。" in n.body_text
    assert "[国債入札の結果](https://links.example.com/ja/1)" in n.body_text
    assert "配信停止" not in n.body_text


def test_japanese_shift_jis_with_cp932_chars():
    n = load("synthetic_ja_sjis.eml")
    assert "①②㈱ｶﾀｶﾅ" in n.body_text  # cp932 extensions survive
    assert "�" not in n.body_text  # no replacement chars


def test_sender_domain_filter():
    allowed = ["news.bloomberg.com", "mail.bloombergbusiness.com"]
    assert domain_allowed(sender_domain("Bloomberg <noreply@news.bloomberg.com>"), allowed)
    assert domain_allowed(sender_domain("x@sub.mail.bloombergbusiness.com"), allowed)
    assert not domain_allowed(sender_domain("spoof@bloomberg.com.evil.io"), allowed)
    assert not domain_allowed(sender_domain("x@notnews.bloomberg.com"), allowed)


@pytest.mark.parametrize("path", REAL, ids=[p.name for p in REAL])
def test_real_samples_local_only(path):
    """Real newsletters stay local (gitignored). They only need to parse cleanly."""
    n = parse_raw_email(path.read_bytes())
    assert n.body_text and "�" not in n.body_text
    assert "unsubscribe" not in n.body_text.lower()
