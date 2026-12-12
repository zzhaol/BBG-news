"""Create synthetic newsletter emails for tests (no real Bloomberg content)."""
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.header import Header
from pathlib import Path

OUT = Path(__file__).parent / "fixtures"

EN_HTML = """<html><head><style>.x{color:red}</style><title>t</title></head><body>
<div style="display:none;max-height:0">Preheader text that should vanish&#847;&zwnj;</div>
<table><tr><td><a href="https://example.com/view">View in browser</a></td></tr></table>
<h1>Markets Daily: Synthetic Edition</h1>
<p>Treasuries rallied as traders priced more cuts. The 10-year yield fell 8bp to 4.12%.</p>
<p>Read more: <a href="https://links.example.com/s/c/abc123?x=1">Fed officials split on pace</a></p>
<p><img src="https://track.example.com/pixel.gif" width="1" height="1"></p>
<p>Japan's long-term yields climbed after a weak 30-year auction.</p>
<p><a href="https://twitter.com/share">Share</a></p>
<table><tr><td>You received this email because you subscribed. <a href="https://example.com/unsub">Unsubscribe</a> | Privacy Policy<br>Bloomberg L.P. 731 Lexington Ave</td></tr></table>
</body></html>"""

JA_HTML = """<html><body>
<p>日銀は金融政策決定会合で政策金利を据え置いた。長期金利は1.10%に上昇。</p>
<p>円相場は1ドル=150円台前半で推移。①②㈱ｶﾀｶﾅ</p>
<p><a href="https://links.example.com/ja/1">国債入札の結果</a></p>
<p>配信停止はこちら <a href="https://example.com/unsub">配信停止</a></p>
</body></html>"""


def build():
    OUT.mkdir(exist_ok=True)
    m = MIMEMultipart("alternative")
    m["From"] = "Bloomberg <noreply@news.bloomberg.com>"
    m["Subject"] = "Markets Daily: Synthetic Edition"
    m["Date"] = "Thu, 10 Dec 2026 22:05:00 +0000"
    m.attach(MIMEText("plain fallback", "plain", "utf-8"))
    m.attach(MIMEText(EN_HTML, "html", "utf-8"))
    (OUT / "synthetic_en.eml").write_bytes(m.as_bytes())

    m = MIMEMultipart("alternative")
    m["From"] = "Bloomberg <noreply@mail.bloombergbusiness.com>"
    m["Subject"] = Header("ブルームバーグ 朝のニュース", "iso-2022-jp").encode()
    m["Date"] = "Fri, 11 Dec 2026 06:30:00 +0900"
    # Plain iso-2022-jp cannot hold cp932-only or half-width chars, so drop them here.
    html_ja = JA_HTML.replace("①②㈱ｶﾀｶﾅ", "")
    m.attach(MIMEText(html_ja, "html", "iso-2022-jp"))
    (OUT / "synthetic_ja_iso2022.eml").write_bytes(m.as_bytes())

    # Shift_JIS declared, but bytes use cp932 extensions (common in Japan).
    import base64
    body = base64.encodebytes(JA_HTML.encode("cp932")).decode("ascii")
    raw = (
        "From: Bloomberg <noreply@news.bloomberg.com>\r\n"
        "Subject: Synthetic SJIS\r\n"
        "Date: Fri, 11 Dec 2026 07:00:00 +0900\r\n"
        "MIME-Version: 1.0\r\n"
        'Content-Type: text/html; charset="Shift_JIS"\r\n'
        "Content-Transfer-Encoding: base64\r\n\r\n" + body
    )
    (OUT / "synthetic_ja_sjis.eml").write_bytes(raw.encode("ascii"))

if __name__ == "__main__":
    build()
