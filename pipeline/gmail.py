"""Read newsletters from Gmail with the REST API (read-only scope).

Auth: OAuth client id/secret + refresh token in env vars (GitHub Secrets).
No token.json on disk. The access token lives only in memory.
"""
from __future__ import annotations

import base64
import logging
from datetime import datetime

import requests
from tenacity import retry, retry_if_exception, stop_after_attempt, wait_exponential

from .clean import Newsletter, domain_allowed, parse_raw_email, sender_domain
from .config import secret

log = logging.getLogger(__name__)
TOKEN_URL = "https://oauth2.googleapis.com/token"
API = "https://gmail.googleapis.com/gmail/v1/users/me"
TIMEOUT = 30


class GmailAuthError(RuntimeError):
    """Refresh token is revoked or expired. User must re-authorize."""


REAUTH_HELP = (
    "Gmail refresh token was rejected (revoked or expired). Re-authorize: run "
    "tools/get_refresh_token.py (or use Google OAuth Playground) and update the "
    "GMAIL_REFRESH_TOKEN secret. See README > Gmail setup > Re-auth. "
    "Tip: set the OAuth consent screen to 'In production' so tokens do not expire after 7 days."
)


def _retryable(exc: BaseException) -> bool:
    if isinstance(exc, (requests.ConnectionError, requests.Timeout)):
        return True
    if isinstance(exc, requests.HTTPError) and exc.response is not None:
        return exc.response.status_code == 429 or exc.response.status_code >= 500
    return False


_retry = retry(
    retry=retry_if_exception(_retryable),
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=2, min=2, max=30),
    reraise=True,
)


@_retry
def access_token() -> str:
    data = {
        "client_id": secret("GMAIL_CLIENT_ID"),
        "client_secret": secret("GMAIL_CLIENT_SECRET"),
        "refresh_token": secret("GMAIL_REFRESH_TOKEN"),
        "grant_type": "refresh_token",
    }
    r = requests.post(TOKEN_URL, data=data, timeout=TIMEOUT)
    if r.status_code in (400, 401):
        err = ""
        try:
            err = r.json().get("error", "")
        except ValueError:
            pass
        raise GmailAuthError(f"{REAUTH_HELP} (Google said: {err or r.status_code})")
    r.raise_for_status()
    return r.json()["access_token"]


class Gmail:
    def __init__(self, token: str | None = None):
        self.s = requests.Session()
        self.s.headers["Authorization"] = f"Bearer {token or access_token()}"

    @_retry
    def _get(self, path: str, params: dict | None = None) -> dict:
        r = self.s.get(f"{API}/{path}", params=params, timeout=TIMEOUT)
        if r.status_code == 401:
            raise GmailAuthError(REAUTH_HELP)
        r.raise_for_status()
        return r.json()

    def list_ids(self, query: str, limit: int) -> list[str]:
        ids: list[str] = []
        page = None
        while len(ids) < limit:
            params = {"q": query, "maxResults": min(100, limit)}
            if page:
                params["pageToken"] = page
            data = self._get("messages", params)
            ids += [m["id"] for m in data.get("messages", [])]
            page = data.get("nextPageToken")
            if not page:
                break
        return ids[:limit]

    def get_raw(self, msg_id: str) -> tuple[bytes, int]:
        data = self._get(f"messages/{msg_id}", {"format": "raw"})
        raw = base64.urlsafe_b64decode(data["raw"] + "=" * (-len(data["raw"]) % 4))
        return raw, int(data.get("internalDate", 0))


def build_query(label: str, start: datetime, end: datetime | None = None) -> str:
    # Gmail accepts epoch seconds in after:/before:. Quote labels with spaces.
    lab = f'"{label}"' if " " in label else label
    q = f"label:{lab} after:{int(start.timestamp())}"
    if end is not None:
        q += f" before:{int(end.timestamp())}"
    return q


def fetch_newsletters(cfg: dict, start: datetime, end: datetime | None = None, client: Gmail | None = None) -> list[Newsletter]:
    g = cfg["gmail"]
    client = client or Gmail()
    ids = client.list_ids(build_query(g["label"], start, end), g.get("max_messages", 60))
    out: dict[str, Newsletter] = {}  # dedup on Gmail message id
    skipped = 0
    for mid in ids:
        if mid in out:
            continue
        raw, internal_ms = client.get_raw(mid)
        nl = parse_raw_email(raw, gmail_id=mid, internal_date_ms=internal_ms)
        if not domain_allowed(sender_domain(nl.sender), g["sender_domains"]):
            skipped += 1
            continue
        if nl.received_at_utc < start or (end and nl.received_at_utc >= end):
            continue
        out[mid] = nl
    # Log counts only. Never log newsletter text: Actions logs are public.
    log.info("gmail: %d ids, %d kept, %d skipped (sender domain)", len(ids), len(out), skipped)
    return sorted(out.values(), key=lambda n: n.received_at_utc)
