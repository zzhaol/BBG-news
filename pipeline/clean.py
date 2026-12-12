"""Parse raw newsletter emails (MIME) and clean HTML to readable text.

Rules:
- Decode each MIME part with its declared charset; output is UTF-8 text.
- Never translate and never drop non-ASCII text (Japanese etc.).
- Strip images, tracking pixels, styles, hidden preheaders, footers and
  unsubscribe blocks. Keep article links as [title](url).
- Links are kept as text only. This module never fetches any URL.
"""
from __future__ import annotations

import email
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email import policy
from email.message import EmailMessage
from email.utils import parseaddr, parsedate_to_datetime

import html2text
from bs4 import BeautifulSoup, Comment

# Charsets that mail clients declare but that need a wider Python codec.
CHARSET_ALIASES = {
    "shift_jis": "cp932",
    "shift-jis": "cp932",
    "sjis": "cp932",
    "x-sjis": "cp932",
    "windows-31j": "cp932",
    "iso-2022-jp": "iso2022_jp_ext",
    "euc-jp": "euc_jis_2004",
    "gb2312": "gb18030",
    "gbk": "gb18030",
    "ks_c_5601-1987": "cp949",
}

FOOTER_PATTERNS = re.compile(
    r"(unsubscribe|manage (your )?(preferences|subscriptions|newsletters)|"
    r"view (it )?in (your )?browser|view online|privacy policy|"
    r"you (are )?receiv(ed|ing) this|sent to you by|was sent to|"
    r"update your (email )?preferences|terms of service|contact us|"
    r"731 lexington|bloomberg l\.?p\.? all rights reserved|©\s*\d{4} bloomberg|"
    r"follow us on|download the app|forward(ed)? (this|to a friend)|"
    r"配信停止|配信解除|購読の?解除|登録解除|ブラウザで表示|プライバシー|このメールは)",
    re.IGNORECASE,
)
# Lines that start the promo/footer tail: everything after is dropped (only in the last half).
TAIL_START = re.compile(
    r"^(#+\s*)?(more from bloomberg|enjoying [^?]{1,60}\? check out|explore all newsletters|follow us|"
    r"like getting this newsletter\?|want more bloomberg|before you go|you received this|"
    r"ブルームバーグのその他のニュースレター|ニュースレター一覧)",
    re.IGNORECASE,
)
DROP_LINE = re.compile(r"^(\[?read in browser\]?|photographer:|photo( illustration)?:|写真：|\[?ブラウザで(表示|読む)\]?)", re.IGNORECASE)
# Lines that are boilerplate even after HTML cleaning.
LINE_DROP = re.compile(
    r"^\s*(\[?\s*(share|tweet|facebook|linkedin|twitter|x|email|whatsapp)\s*\]?(\(.*\))?\s*)+$"
    r"|^\s*(advertisement|sponsored( content)?|広告)\s*$",
    re.IGNORECASE,
)
SOCIAL = re.compile(r"//(www\.)?(twitter|x|facebook|linkedin|instagram|youtube|t\.me|wa\.me)\.com?/|/share\b|mailto:", re.I)
INVISIBLE = re.compile("[​‌‍⁠﻿͏­  ]")
HIDDEN_STYLE = re.compile(
    r"display\s*:\s*none|visibility\s*:\s*hidden|max-height\s*:\s*0|font-size\s*:\s*0|mso-hide\s*:\s*all",
    re.IGNORECASE,
)


@dataclass
class Newsletter:
    gmail_id: str
    sender: str
    subject: str
    received_at_utc: datetime
    body_text: str
    links: list[str] = field(default_factory=list)

    @property
    def char_count(self) -> int:
        return len(self.body_text)


# ---------------------------------------------------------------- MIME


def decode_part(part: EmailMessage) -> str:
    payload = part.get_payload(decode=True)
    if payload is None:
        return ""
    declared = (part.get_content_charset() or "").lower().strip()
    candidates = []
    if declared:
        candidates += [CHARSET_ALIASES.get(declared, declared), declared]
    candidates += ["utf-8", "cp932", "latin-1"]
    for cs in dict.fromkeys(candidates):
        try:
            return payload.decode(cs)
        except (LookupError, UnicodeDecodeError):
            continue
    return payload.decode("utf-8", errors="replace")  # pragma: no cover (latin-1 always works)


def pick_body(msg: EmailMessage) -> tuple[str, str]:
    """Return (kind, text) where kind is 'html' or 'plain'."""
    html_part = plain_part = None
    for part in msg.walk():
        if part.is_multipart() or part.get_content_disposition() == "attachment":
            continue
        ctype = part.get_content_type()
        if ctype == "text/html" and html_part is None:
            html_part = part
        elif ctype == "text/plain" and plain_part is None:
            plain_part = part
    if html_part is not None:
        return "html", decode_part(html_part)
    if plain_part is not None:
        return "plain", decode_part(plain_part)
    return "plain", ""


def sender_domain(from_header: str) -> str:
    addr = parseaddr(from_header)[1].lower()
    return addr.rsplit("@", 1)[-1] if "@" in addr else ""


def domain_allowed(domain: str, allowed: list[str]) -> bool:
    domain = domain.lower()
    return any(domain == d.lower() or domain.endswith("." + d.lower()) for d in allowed)


def parse_raw_email(raw: bytes, gmail_id: str = "", internal_date_ms: int | None = None) -> Newsletter:
    msg = email.message_from_bytes(raw, policy=policy.default)
    subject = str(msg.get("Subject", "") or "").strip()
    sender = str(msg.get("From", "") or "").strip()
    if internal_date_ms:
        received = datetime.fromtimestamp(internal_date_ms / 1000, tz=timezone.utc)
    else:
        try:
            received = parsedate_to_datetime(str(msg.get("Date"))).astimezone(timezone.utc)
        except (TypeError, ValueError):
            received = datetime.now(timezone.utc)
    kind, text = pick_body(msg)
    body, links = (html_to_text(text) if kind == "html" else (normalize_text(text), []))
    return Newsletter(
        gmail_id=gmail_id or str(msg.get("Message-ID", "")).strip("<> "),
        sender=sender,
        subject=subject,
        received_at_utc=received,
        body_text=body,
        links=links,
    )


# ---------------------------------------------------------------- HTML


def _remove_footer_blocks(soup: BeautifulSoup) -> None:
    for node in list(soup.find_all(string=FOOTER_PATTERNS)):
        if getattr(node, "parent", None) is None:  # already removed with an ancestor
            continue
        # Climb to the biggest ancestor that is still a small block.
        target = node.parent
        while (
            target.parent is not None
            and target.parent.name not in ("body", "html", "[document]")
            and len(target.parent.get_text(" ", strip=True)) < 400
        ):
            target = target.parent
        if len(target.get_text(" ", strip=True)) < 400:
            target.decompose()


def html_to_text(html: str) -> tuple[str, list[str]]:
    soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style", "head", "img", "noscript", "svg", "meta", "link", "picture", "video", "form", "button"]):
        tag.decompose()
    for c in soup.find_all(string=lambda s: isinstance(s, Comment)):
        c.extract()
    for tag in soup.find_all(style=HIDDEN_STYLE):
        tag.decompose()
    for tag in soup.find_all(attrs={"hidden": True}):
        tag.decompose()
    _remove_footer_blocks(soup)

    links: list[str] = []
    for a in soup.find_all("a"):
        href = (a.get("href") or "").strip()
        label = a.get_text(" ", strip=True)
        if not href.startswith("http") or not label:
            a.unwrap()
            continue
        if SOCIAL.search(href):
            a.decompose()
            continue
        if href not in links:
            links.append(href)

    conv = html2text.HTML2Text()
    conv.body_width = 0
    conv.ignore_images = True
    conv.ignore_emphasis = True
    conv.ignore_tables = True
    conv.protect_links = True
    conv.unicode_snob = True  # keep non-ASCII as is
    conv.single_line_break = True
    text = conv.handle(str(soup))
    return normalize_text(text), links


def _cut_tail(lines: list[str]) -> list[str]:
    half = len(lines) // 2
    for i in range(half, len(lines)):
        if TAIL_START.match(lines[i]):
            return lines[:i]
    return lines


def normalize_text(text: str) -> str:
    text = INVISIBLE.sub("", text).replace(" ", " ").replace("\r\n", "\n")
    # html2text protect_links form: ](<url>) or ](<url> "title")
    text = re.sub(r"\]\(<([^>]+)>(?:\s+\"[^\"]*\")?\)", r"](\1)", text)
    out: list[str] = []
    for line in text.split("\n"):
        line = re.sub(r"[ \t]+", " ", line).strip()
        if line in {"|", "---", "* * *", "_", "-"} or LINE_DROP.match(line) or DROP_LINE.match(line):
            line = ""
        out.append(line)
    out = _cut_tail(out)
    text = "\n".join(out)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()
