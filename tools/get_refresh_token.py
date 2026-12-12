#!/usr/bin/env python3
"""One-time helper: get a Gmail read-only refresh token (optional path).

You can instead use Google OAuth Playground (see README), which needs no local run.

  python tools/get_refresh_token.py CLIENT_ID CLIENT_SECRET

Opens the browser, you sign in to the NEWSLETTER Gmail account, and it prints
the refresh token. Put it in the GitHub secret GMAIL_REFRESH_TOKEN. Do not
commit it or paste it in chat. Uses a Desktop-app OAuth client.
"""
import http.server
import secrets
import sys
import threading
import urllib.parse
import webbrowser

import requests

SCOPE = "https://www.googleapis.com/auth/gmail.readonly"


def main() -> None:
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    client_id, client_secret = sys.argv[1], sys.argv[2]
    state = secrets.token_urlsafe(16)
    result: dict = {}

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(self.path).query))
            if q.get("state") == state:
                result.update(q)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"Done. You can close this tab.")

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    redirect = f"http://127.0.0.1:{srv.server_port}/"
    url = "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode({
        "client_id": client_id, "redirect_uri": redirect, "response_type": "code", "scope": SCOPE,
        "access_type": "offline", "prompt": "consent", "state": state,
    })
    threading.Thread(target=srv.handle_request, daemon=True).start()
    print("Opening browser. If it does not open, visit:\n" + url)
    webbrowser.open(url)
    while "code" not in result and "error" not in result:
        threading.Event().wait(0.5)
    if "error" in result:
        sys.exit("Google returned: " + result["error"])
    r = requests.post("https://oauth2.googleapis.com/token", data={
        "code": result["code"], "client_id": client_id, "client_secret": client_secret,
        "redirect_uri": redirect, "grant_type": "authorization_code"}, timeout=30)
    r.raise_for_status()
    tok = r.json().get("refresh_token")
    if not tok:
        sys.exit("No refresh_token returned. Remove the app's access at myaccount.google.com/permissions and retry.")
    print("\nGMAIL_REFRESH_TOKEN =", tok)


if __name__ == "__main__":
    main()
