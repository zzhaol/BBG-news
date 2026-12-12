"""Weekly report: LLM summary of the past week from daily notes + weekly market moves."""
from __future__ import annotations

import json
import logging
import re
from datetime import date, datetime, timedelta

from . import crypto, rag
from .config import DIGEST_DIR, HKT, ROOT, SITE_DATA
from .digest import estimate_tokens
from .llm import generate

log = logging.getLogger(__name__)
WEEKLY_DIR = SITE_DATA / "weekly"
INDEX = WEEKLY_DIR / "index.json"
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

# Series for "week in numbers" (keys from market.json), in display order.
KEY_SERIES = [
    "ust:2y", "ust:10y", "ust:30y", "ust:2s10s", "jgb:10y", "jgb:30y", "cgb:10y", "ecb:10y",
    "spr:ust-jgb", "spr:ust-cgb", "hibor:1M", "f:BAMLC0A0CM", "f:BAMLH0A0HYM2", "y:^MOVE", "y:^VIX",
    "y:DX-Y.NYB", "y:JPY=X", "y:CNH=X", "y:EURUSD=X", "y:ES=F", "y:^N225", "y:^HSI", "y:000300.SS",
    "y:CL=F", "y:GC=F", "y:HG=F",
]


def week_of(d: date) -> tuple[str, date, date]:
    """ISO week key and its Monday..Sunday range."""
    y, w, _ = d.isocalendar()
    mon = d - timedelta(days=d.weekday())
    return f"{y}-W{w:02d}", mon, mon + timedelta(days=6)


def due(now: datetime, day: str, time_hkt: str) -> bool:
    local = now.astimezone(HKT)
    target = DAYS.index(day)
    hh, mm = (int(x) for x in time_hkt.split(":"))
    return local.weekday() > target or (local.weekday() == target and (local.hour, local.minute) >= (hh, mm))


def path(key: str):
    return WEEKLY_DIR / f"{key}.json"


def exists(key: str) -> bool:
    return path(key).exists()


def week_moves(market: dict) -> list[dict]:
    out = []
    S = market.get("series", {})
    for k in KEY_SERIES:
        s = S.get(k)
        if s and s.get("chg_1w") is not None:
            out.append({"key": k, "name": s["name"], "unit": s["unit"], "last": s["last"], "chg_1w": s["chg_1w"], "date": s["last_date"]})
    return out


def moves_text(moves: list[dict]) -> str:
    def f(m):
        c = m["chg_1w"]
        return f"{c:+.1f}bp" if m["unit"] in ("yield", "spread") else f"{c:+.2f}%" if m["unit"] == "price" else f"{c:+.2f}"
    return "\n".join(f"{m['name']:<30} last {m['last']:>10.3f}  1w {f(m):>9}  (as of {m['date']})" for m in moves) or "not available"


def notes_text(password: str, start: date, end: date, max_tokens: int) -> tuple[str, int]:
    blocks, n = [], 0
    d = start
    while d <= end:
        iso = d.isoformat()
        if (DIGEST_DIR / f"{iso}.json").exists() and (p := rag.load_payload(iso, password)):
            n += 1
            cards = (p.get("analysis") or {}).get("letters", [])
            card_lines = "\n".join(f"  - {c['headline']}: {c['market_effect']} Outlook: {c['outlook']}" for c in cards if c.get("relevance", 0) > 0)
            note = re.sub(r"\nLINKS:.*", "", p.get("note", ""), flags=re.S)
            blocks.append(f"=== {d:%a %d %b %Y} ===\n{note}\nCards:\n{card_lines or '  (none)'}")
        d += timedelta(days=1)
    text = "\n\n".join(blocks)
    while blocks and estimate_tokens(text) > max_tokens:  # keep the newest days if too long
        blocks.pop(0)
        text = "\n\n".join(blocks)
    return text, n


def _s(v, n=900) -> str:
    return str(v or "").strip()[:n]


def parse(raw: str) -> dict:
    m = re.search(r"\{.*\}", raw, re.S)
    if not m:
        raise ValueError("weekly: no JSON object in LLM output")
    d = json.loads(m.group(0))
    if not _s(d.get("headline")):
        raise ValueError("weekly: empty headline")
    reg = d.get("regions") or {}
    return {
        "headline": _s(d.get("headline"), 200),
        "summary": _s(d.get("summary"), 1500),
        "themes": [{"title": _s(t.get("title"), 100), "detail": _s(t.get("detail")), "direction": _s(t.get("direction"), 120),
                    "markets": [str(x)[:12] for x in (t.get("markets") or [])][:8]} for t in (d.get("themes") or [])[:6] if isinstance(t, dict)],
        "regions": {k: _s(reg.get(k)) for k in ("us", "china_hk", "japan", "europe")},
        "what_moved": [{"market": _s(w.get("market"), 60), "move": _s(w.get("move"), 30), "why": _s(w.get("why"), 300)}
                       for w in (d.get("what_moved") or [])[:10] if isinstance(w, dict)],
        "calls_review": _s(d.get("calls_review"), 1200),
        "next_week": [{"when": _s(e.get("when"), 40), "event": _s(e.get("event"), 160), "why": _s(e.get("why"), 300)}
                      for e in (d.get("next_week") or [])[:10] if isinstance(e, dict)],
        "risks": [_s(r, 300) for r in (d.get("risks") or [])[:3]],
    }


def build(cfg: dict, password: str, market: dict, start: date, end: date) -> tuple[dict, dict]:
    moves = week_moves(market)
    notes, n_notes = notes_text(password, start, end, cfg["llm"].get("max_input_tokens", 60000) - 6000)
    user = (f"WEEK: {start:%a %d %b} to {end:%a %d %b %Y}\n\nWEEK IN NUMBERS:\n{moves_text(moves)}\n\n"
            f"DAILY NOTES ({n_notes}):\n{notes or 'no daily notes this week'}")
    system = (ROOT / "prompts" / "weekly_report.md").read_text(encoding="utf-8")
    res = generate({**cfg["llm"], "temperature": 0.3}, system, user, json_mode=True)
    report = parse(res.text)
    meta = {"notes_used": n_notes, "model": f"{res.provider}/{res.model}", "input_tokens": res.input_tokens, "output_tokens": res.output_tokens}
    return {"v": 1, "report": report, "moves": moves, "week_start": start.isoformat(), "week_end": end.isoformat()}, meta


def save(key: str, blob: dict, meta: dict) -> None:
    WEEKLY_DIR.mkdir(parents=True, exist_ok=True)
    path(key).write_text(crypto.dumps(blob) + "\n", encoding="utf-8")
    try:
        index = json.loads(INDEX.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        index = []
    index = [e for e in index if e.get("week") != key] + [{"week": key, **meta}]
    index.sort(key=lambda e: e["week"], reverse=True)
    INDEX.write_text(json.dumps(index, indent=1) + "\n", encoding="utf-8")
