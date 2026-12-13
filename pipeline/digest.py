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
    # Calibrated on real runs: newsletter text tokenizes at about chars/2 (numbers, tickers, names).
    return int(cjk * 1.2 + (len(text) - cjk) / 2.0) + 1


def load_system_prompt() -> str:
    return (ROOT / "prompts" / "digest_system.md").read_text(encoding="utf-8")


MD_LINK = re.compile(r"\]\((https?://[^)\s]+)\)")
REF = re.compile(r"\bL(\d{1,4})\b")


def shorten_links(bodies: list[str]) -> tuple[list[str], dict[str, str]]:
    """Replace long (tracking) URLs with short refs L1, L2 ... to save tokens."""
    refs: dict[str, str] = {}
    by_url: dict[str, str] = {}

    def sub(m: re.Match) -> str:
        url = m.group(1)
        if url not in by_url:
            by_url[url] = f"L{len(by_url) + 1}"
            refs[by_url[url]] = url
        return f"]({by_url[url]})"

    return [MD_LINK.sub(sub, b) for b in bodies], refs


def expand_links(text: str, refs: dict[str, str]) -> str:
    """Put the full URLs back into the LLM output. Unknown refs stay as they are."""
    return REF.sub(lambda m: refs.get(m.group(0), m.group(0)), text)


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


def build_user_message(run_at: datetime, market_block: str | None, newsletters: list[Newsletter], cfg: dict,
                       history: str | None = None) -> tuple[str, dict[str, str]]:
    focus = cfg.get("focus", {})
    head = [
        f"RUN DATE/TIME: {run_at.astimezone(HKT).strftime('%a %d %b %Y %H:%M')} HKT",
        "",
        "READER FOCUS: primary=" + ", ".join(focus.get("primary", []))
        + "; secondary=" + ", ".join(focus.get("secondary", []))
        + "; demote=" + ", ".join(focus.get("demote", [])),
        "",
        "LINK FORMAT: article links in the newsletters are written as short refs, e.g. [title](L12). "
        "In LINKS, write one per line as: title — L12. Use only refs that appear in the input.",
        "",
        "MARKET DATA SNAPSHOT:",
        market_block or "market data unavailable today",
        "",
    ]
    if history:
        head += [
            "CONTEXT FROM PAST NOTES (retrieved from the archive; use only for continuity: say if a story is new,",
            "continuing or reversing; never present it as today's news):",
            history,
            "",
        ]
    head += [f"NEWSLETTERS ({len(newsletters)}):"]
    fixed = "\n".join(head)
    short, refs = shorten_links([n.body_text for n in newsletters])
    letters = [Newsletter(n.gmail_id, n.sender, n.subject, n.received_at_utc, b) for n, b in zip(newsletters, short)]
    sys_tokens = estimate_tokens(load_system_prompt())
    budget = cfg["llm"].get("max_input_tokens", 60000) - estimate_tokens(fixed) - sys_tokens - 500
    bodies = fit_bodies(letters, max(budget - sum(estimate_tokens(header(n)) for n in letters), 1000))
    parts = [fixed]
    for nl, body in zip(letters, bodies):
        parts += ["", header(nl), body]
    return "\n".join(parts), refs


def retrieval_query(newsletters: list[Newsletter]) -> str:
    return "\n".join(f"{n.subject}\n{n.body_text[:600]}" for n in newsletters)


def make_digest(cfg: dict, run_at: datetime, market_block: str | None, newsletters: list[Newsletter],
                history: str | None = None) -> tuple[LLMResult, int]:
    user, refs = build_user_message(run_at, market_block, newsletters, cfg, history)
    est = estimate_tokens(user)
    result = generate(cfg["llm"], load_system_prompt(), user)
    result.text = expand_links(result.text, refs)
    return result, est


def empty_notice(run_at: datetime, start: datetime) -> str:
    return (
        f"FI WRAP — {run_at.astimezone(HKT):%a %d %b %Y} — NOTICE\n\n"
        f"No newsletters received since {start.astimezone(HKT):%a %d %b %H:%M} HKT. "
        "Check the Gmail label/filter (label BBG) and the sender domains in config.yaml."
    )
