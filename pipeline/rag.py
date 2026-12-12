"""Retrieval over the archive of past notes and newsletter cards (RAG).

The archive is the encrypted notes already in site/data/digests/. At run time
we decrypt recent ones with DIGEST_PASSWORD, split them into small documents
(one per newsletter card, one per note section), and rank them with BM25
against today's newsletters. The top hits go into the prompt as context, so
the LLM can say if a story is new, continuing, or reversing.

Pure Python, no vector DB: the archive is small (a few hundred documents).
"""
from __future__ import annotations

import json
import logging
import math
import re
from collections import Counter
from dataclasses import dataclass
from datetime import date, timedelta

from . import crypto, store

log = logging.getLogger(__name__)
WORD = re.compile(r"[a-z0-9][a-z0-9.%-]*", re.I)
CJK = re.compile(r"[぀-ヿ㐀-䶿一-鿿]+")
STOP = set("the a an and or of to in on for with at by from is are was were be been it its this that as into over after "
           "than more less up down new says said will would could may might has have had not no but if so".split())
SECTION = re.compile(r"^(THEME OF THE DAY|CROWDED TRADE / PAIN|DESK NOTES|TODAY'S CATALYSTS \(HKT\)|CONTRARIAN / TENSION|LINKS):", re.M)


@dataclass
class Doc:
    date: str
    kind: str  # card | note
    title: str
    text: str


def tokens(text: str) -> list[str]:
    out = [w.lower().strip(".-") for w in WORD.findall(text)]
    out = [w for w in out if w and w not in STOP and len(w) > 1]
    for run in CJK.findall(text):  # character bigrams for Japanese/Chinese
        out += [run[i : i + 2] for i in range(max(1, len(run) - 1))]
    return out


def load_payload(run_date: str, password: str) -> dict | None:
    try:
        blob = json.loads(store.digest_path(run_date).read_text(encoding="utf-8"))
        plain = crypto.decrypt(blob, password)
    except Exception:
        return None
    try:
        return json.loads(plain) if plain.lstrip().startswith("{") else {"note": plain}
    except json.JSONDecodeError:
        return {"note": plain}


def docs_from_payload(run_date: str, p: dict) -> list[Doc]:
    docs: list[Doc] = []
    for c in (p.get("analysis") or {}).get("letters", []):
        if c.get("relevance", 0) == 0:
            continue
        docs.append(Doc(run_date, "card", c.get("headline", ""),
                        f"{c.get('summary', '')} Effect: {c.get('market_effect', '')} Outlook: {c.get('outlook', '')}"))
    note = p.get("note") or ""
    parts = SECTION.split(note)
    # parts = [pre, name1, body1, name2, body2, ...]
    for i in range(1, len(parts) - 1, 2):
        name, body = parts[i], parts[i + 1].strip()
        if name != "LINKS" and body:
            docs.append(Doc(run_date, "note", name.title(), body[:1200]))
    return docs


def load_archive(password: str, before: str, days: int = 30) -> list[Doc]:
    end = date.fromisoformat(before)
    docs: list[Doc] = []
    for i in range(1, days + 1):
        d = (end - timedelta(days=i)).isoformat()
        if store.digest_exists(d) and (p := load_payload(d, password)):
            docs += docs_from_payload(d, p)
    log.info("rag: %d archive documents from last %d days", len(docs), days)
    return docs


class BM25:
    def __init__(self, docs: list[Doc], k1: float = 1.4, b: float = 0.75):
        self.docs = docs
        self.toks = [tokens(d.title + " " + d.text) for d in docs]
        self.avg = sum(map(len, self.toks)) / max(len(self.toks), 1)
        df = Counter(t for ts in self.toks for t in set(ts))
        n = len(docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}
        self.tf = [Counter(ts) for ts in self.toks]
        self.k1, self.b = k1, b

    def score(self, q: list[str], i: int) -> float:
        tf, ln = self.tf[i], len(self.toks[i])
        s = 0.0
        for t in set(q):
            if t in tf:
                f = tf[t]
                s += self.idf[t] * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * ln / (self.avg or 1)))
        return s

    def search(self, query: str, k: int = 8, min_score: float = 1.0) -> list[tuple[float, Doc]]:
        q = tokens(query)
        ranked = sorted(((self.score(q, i), d) for i, d in enumerate(self.docs)), key=lambda x: -x[0])
        return [(s, d) for s, d in ranked[:k] if s >= min_score]


def context_block(hits: list[tuple[float, Doc]], max_chars: int = 6000) -> str | None:
    if not hits:
        return None
    lines, used = [], 0
    for _, d in hits:
        line = f"- [{d.date}] {d.title}: {d.text}"
        if used + len(line) > max_chars:
            break
        lines.append(line)
        used += len(line)
    return "\n".join(lines)


def retrieve_for(query: str, password: str | None, before: str, days: int = 30, k: int = 8) -> str | None:
    """Best-effort: returns a context block or None. Never raises."""
    if not password:
        return None
    try:
        docs = load_archive(password, before, days)
        return context_block(BM25(docs).search(query, k)) if docs else None
    except Exception as exc:  # retrieval must never block the run
        log.warning("rag failed: %s", exc)
        return None
