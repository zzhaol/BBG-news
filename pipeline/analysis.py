"""Per-newsletter analysis for the dashboard cards (structured JSON).

Best-effort: if this step fails, the morning note is still published.
"""
from __future__ import annotations

import json
import re
from datetime import datetime

from .clean import Newsletter
from .config import HKT, ROOT
from .digest import estimate_tokens, fit_bodies, shorten_links
from .llm import generate

ASSETS = ["rates", "usd", "jpy", "equities", "credit", "oil", "gold"]


def load_prompt() -> str:
    return (ROOT / "prompts" / "letter_analysis.md").read_text(encoding="utf-8")


def build_input(market_block: str | None, letters: list[Newsletter], max_tokens: int, history: str | None = None) -> str:
    short, _ = shorten_links([n.body_text for n in letters])
    # Links are not needed here: drop the refs to save tokens.
    short = [re.sub(r"\]\(L\d+\)", "]", b) for b in short]
    heads = [f"=== id={f'N{i + 1}'} | {n.sender} | {n.subject} | {n.received_at_utc.astimezone(HKT):%a %d %b %H:%M} HKT ===" for i, n in enumerate(letters)]
    fixed = "MARKET DATA SNAPSHOT:\n" + (market_block or "market data unavailable today") + "\n\n"
    if history:
        fixed += "CONTEXT FROM PAST NOTES (for continuity only; in outlook, say if a story continues or reverses):\n" + history + "\n\n"
    fixed += "NEWSLETTERS:\n"
    tmp = [Newsletter(n.gmail_id, n.sender, n.subject, n.received_at_utc, b) for n, b in zip(letters, short)]
    budget = max_tokens - estimate_tokens(fixed) - estimate_tokens(load_prompt()) - sum(estimate_tokens(h) for h in heads) - 500
    bodies = fit_bodies(tmp, max(budget, 1000))
    return fixed + "\n\n".join(f"{h}\n{b}" for h, b in zip(heads, bodies))


def _clip(v, lo=-2, hi=2) -> int:
    try:
        return max(lo, min(hi, int(round(float(v)))))
    except (TypeError, ValueError):
        return 0


def _text(v, n=600) -> str:
    return str(v or "").strip()[:n]


def parse(raw: str, letters: list[Newsletter]) -> dict:
    """Parse and validate the LLM JSON. Unknown keys are dropped; numbers are clipped."""
    m = re.search(r"\{.*\}", raw, re.S)
    if not m:
        raise ValueError("analysis: no JSON object in LLM output")
    data = json.loads(m.group(0))
    by_id = {f"N{i + 1}": n for i, n in enumerate(letters)}
    out_letters = []
    for item in data.get("letters", []):
        nl = by_id.get(str(item.get("id", "")).strip())
        if nl is None:
            continue
        imp = item.get("impacts") or {}
        out_letters.append({
            "id": item["id"],
            "edition": nl.sender.split("<")[0].strip().strip('"') or nl.sender,
            "subject": nl.subject,
            "received_hkt": nl.received_at_utc.astimezone(HKT).strftime("%a %d %b %H:%M"),
            "headline": _text(item.get("headline"), 160),
            "summary": _text(item.get("summary")),
            "market_effect": _text(item.get("market_effect")),
            "outlook": _text(item.get("outlook")),
            "relevance": _clip(item.get("relevance"), 0, 3),
            "tone": _clip(item.get("tone")),
            "impacts": {a: _clip(imp.get(a)) for a in ASSETS},
            "confidence": _text(item.get("confidence"), 10).lower() or "medium",
        })
    if not out_letters:
        raise ValueError("analysis: JSON had no valid letters")
    day = data.get("day") or {}
    dimp = day.get("impacts") or {}
    return {
        "letters": sorted(out_letters, key=lambda x: (-x["relevance"], x["id"])),
        "day": {"headline": _text(day.get("headline"), 160), "outlook": _text(day.get("outlook"), 900),
                "impacts": {a: _clip(dimp.get(a)) for a in ASSETS}},
        "assets": ASSETS,
    }


def analyze(cfg: dict, market_block: str | None, letters: list[Newsletter], history: str | None = None) -> tuple[dict, int, int]:
    llm_cfg = {**cfg["llm"], "temperature": 0.2}
    user = build_input(market_block, letters, cfg["llm"].get("max_input_tokens", 60000), history)
    res = generate(llm_cfg, load_prompt(), user, json_mode=True)
    return parse(res.text, letters), res.input_tokens, res.output_tokens
