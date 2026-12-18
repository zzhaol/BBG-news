"""Daily LLM desk note on European energy, from public market data.

Stored in site/data/energy/notes.json: newest first, last 60 days. Each entry
holds the note encrypted ("blob", same password as the morning note), the input
numbers and run facts, so a failed day is visible.
"""
from __future__ import annotations

import json
import re
from datetime import datetime

from .config import HKT, ROOT, SITE_DATA
from .llm import generate

NOTES = SITE_DATA / "energy" / "notes.json"
KEEP = 60
DRIVERS = ("Gas (TTF)", "Storage", "Carbon (EUA)", "Power and spark spread")


def load() -> list[dict]:
    try:
        return json.loads(NOTES.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return []


def save(notes: list[dict]) -> None:
    NOTES.parent.mkdir(parents=True, exist_ok=True)
    notes = sorted(notes, key=lambda n: n["date"], reverse=True)[:KEEP]
    NOTES.write_text(json.dumps(notes, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


def due(now: datetime, cfg: dict) -> bool:
    local = now.astimezone(HKT)
    if cfg.get("weekdays_only", True) and local.weekday() >= 5:
        return False
    hh, mm = (int(x) for x in cfg.get("time_hkt", "07:30").split(":"))
    return (local.hour, local.minute) >= (hh, mm)


def state_for(notes: list[dict], day: str) -> dict | None:
    return next((n for n in notes if n["date"] == day), None)


def inputs_text(market: dict) -> tuple[str, dict]:
    S = market.get("series", {})
    rows, facts = [], {}
    for key in ("y:TTF=F", "en:ttf_vol", "y:CO2.L", "en:de_da", "en:gen_cost", "en:spark", "en:storage", "en:storage_dev"):
        s = S.get(key)
        if not s:
            rows.append(f"{key}: missing")
            continue
        unit = {"price": "%", "pct": "pp", "level": ""}.get(s["unit"], "")
        ch = lambda v: "n/a" if v is None else f"{v:+.2f}{unit}"  # noqa: E731
        rows.append(f"{s['name']}: {s['last']:.2f} on {s['last_date']} | 1d {ch(s.get('chg_1d'))} | 1w {ch(s.get('chg_1w'))} | 1m {ch(s.get('chg_1m'))}")
        facts[key] = {"name": s["name"], "last": s["last"], "date": s["last_date"]}
    risk = (market.get("energy") or {}).get("risk")
    if risk:
        rows.append(f"RISK SCORE: {risk['score']}/10 ({risk['level']})")
        rows += [f"  - {c['name']}: {c['value'] or 'no data'} -> {c['points']}/{c['max']} ({c['signal']})" for c in risk["components"]]
    return "\n".join(rows), facts


def _s(v, n=600) -> str:
    return str(v or "").strip()[:n]


def parse(raw: str) -> dict:
    m = re.search(r"\{.*\}", raw, re.S)
    if not m:
        raise ValueError("energy note: no JSON in LLM output")
    d = json.loads(m.group(0))
    if not _s(d.get("headline")):
        raise ValueError("energy note: empty headline")
    v = d.get("view") if isinstance(d.get("view"), dict) else {}
    direction = _s(v.get("direction"), 20).lower()
    conviction = _s(v.get("conviction"), 20).lower()
    return {
        "headline": _s(d.get("headline"), 160),
        "overview": _s(d.get("overview"), 900),
        "drivers": [{"name": _s(x.get("name"), 40), "text": _s(x.get("text"))} for x in (d.get("drivers") or [])[:6] if isinstance(x, dict)],
        "risk": _s(d.get("risk"), 600),
        "view": {"market": _s(v.get("market"), 40), "direction": direction if direction in ("bullish", "bearish", "neutral") else "neutral",
                 "conviction": conviction if conviction in ("low", "medium", "high") else "low", "reason": _s(v.get("reason"))},
        "watch": [_s(x, 300) for x in (d.get("watch") or [])[:3]],
    }


def build(cfg: dict, market: dict) -> tuple[dict, dict]:
    text, facts = inputs_text(market)
    system = (ROOT / "prompts" / "energy_note.md").read_text(encoding="utf-8")
    res = generate({**cfg["llm"], "temperature": 0.3}, system, "ENERGY DATA:\n" + text, json_mode=True)
    meta = {"model": f"{res.provider}/{res.model}", "input_tokens": res.input_tokens, "output_tokens": res.output_tokens}
    return parse(res.text), {**meta, "inputs": facts}
