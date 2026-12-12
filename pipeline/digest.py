"""Build the LLM prompt and generate the digest."""
from __future__ import annotations

import re
from datetime import datetime

from .clean import Newsletter
from .config import HKT, ROOT
from .llm import LLMResult, generate

CJK = re.compile(r"[぀-ヿ㐀-䶿一-鿿가-힯＀-￯]")


def estimate_tokens(text: str) -> int:
    """Conservative token estimate. CJK about 1 token/char, other text chars/3.5."""
    cjk = len(CJK.findall(text))
    return int(cjk * 1.0 + (len(text) - cjk) / 3.5) + 1


def load_system_prompt() -> str:
    return (ROOT / "prompts" / "digest_system.md").read_text(encoding="utf-8")


def header(nl: Newsletter) -> str:
    t = nl.received_at_utc.astimezone(HKT).strftime("%a %d %b %H:%M HKT")
    return f"=== {nl.sender} | {nl.subject} | {t} ==="


def fit_bodies(newsletters: list[Newsletter], budget_tokens: int) -> list[str]:
    """Cut each body proportionally from the end (footers go first) to fit the budget."""
    bodies = [n.body_text for n in newsletters]
    total = sum(estimate_tokens(b) for b in bodies)
    if total <= budget_tokens or total == 0:
        return bodies
    ratio = budget_tokens / total
    out = []
    for b in bodies:
        keep = max(200, int(len(b) * ratio))
        out.append(b[:keep].rstrip() + "\n[... cut for length ...]" if keep < len(b) else b)
    return out


def build_user_message(run_at: datetime, market_block: str | None, newsletters: list[Newsletter], cfg: dict) -> str:
    focus = cfg.get("focus", {})
    head = [
        f"RUN DATE/TIME: {run_at.astimezone(HKT).strftime('%a %d %b %Y %H:%M')} HKT",
        "",
        "READER FOCUS: primary=" + ", ".join(focus.get("primary", []))
        + "; secondary=" + ", ".join(focus.get("secondary", []))
        + "; demote=" + ", ".join(focus.get("demote", [])),
        "",
        "MARKET DATA SNAPSHOT:",
        market_block or "market data unavailable today",
        "",
        f"NEWSLETTERS ({len(newsletters)}):",
    ]
    fixed = "\n".join(head)
    sys_tokens = estimate_tokens(load_system_prompt())
    budget = cfg["llm"].get("max_input_tokens", 60000) - estimate_tokens(fixed) - sys_tokens - 500
    bodies = fit_bodies(newsletters, max(budget - sum(estimate_tokens(header(n)) for n in newsletters), 1000))
    parts = [fixed]
    for nl, body in zip(newsletters, bodies):
        parts += ["", header(nl), body]
    return "\n".join(parts)


def make_digest(cfg: dict, run_at: datetime, market_block: str | None, newsletters: list[Newsletter]) -> tuple[LLMResult, int]:
    user = build_user_message(run_at, market_block, newsletters, cfg)
    est = estimate_tokens(user)
    return generate(cfg["llm"], load_system_prompt(), user), est


def empty_notice(run_at: datetime, start: datetime) -> str:
    return (
        f"FI WRAP — {run_at.astimezone(HKT):%a %d %b %Y} — NOTICE\n\n"
        f"No newsletters received since {start.astimezone(HKT):%a %d %b %H:%M} HKT. "
        "Check the Gmail label/filter (label BBG) and the sender domains in config.yaml."
    )
