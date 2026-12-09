"""Fyers API v3 login: generate today's access token and save it locally.

One-time setup (in the Fyers API dashboard):
  1. Log in to https://myaccount.fyers.in > API > Create App
  2. App name e.g. "Scalper", Redirect URI: https://trade.fyers.in/api-login/redirect-uri/index.html
     (any URI you control is fine, but it must match exactly what you pass here)
  3. Note your App ID (client_id, e.g. XC4XXXXM-100) and Secret Key

Daily use:
  python auth.py --client-id XXXX-100 --secret-key YOUR_SECRET
  (or set env FYERS_CLIENT_ID / FYERS_SECRET_KEY / FYERS_REDIRECT_URI once)

  1. It prints a login URL - open it, log in to Fyers.
  2. After the redirect, copy the auth_code from the URL (?auth_code=...).
  3. Paste it here when asked. The token is saved to data/.fyers_token.json
     and main.py picks it up automatically (valid for the trading day).

Your secret and token are NEVER printed back or sent anywhere.
"""
from __future__ import annotations

import argparse
import os
import sys

from fyers_client import TOKEN_FILE, save_token

DEFAULT_REDIRECT = "https://trade.fyers.in/api-login/redirect-uri/index.html"


def main() -> None:
    ap = argparse.ArgumentParser(description="Generate a Fyers API v3 access token (saved locally)")
    ap.add_argument("--client-id", default=os.getenv("FYERS_CLIENT_ID", ""), help="App ID e.g. XXXX-100")
    ap.add_argument("--secret-key", default=os.getenv("FYERS_SECRET_KEY", ""), help="App secret key")
    ap.add_argument("--redirect-uri", default=os.getenv("FYERS_REDIRECT_URI", DEFAULT_REDIRECT))
    ap.add_argument("--auth-code", default="", help="skip the prompt by passing the auth_code from the URL")
    args = ap.parse_args()

    client_id = args.client_id.strip()
    secret_key = args.secret_key.strip()
    if not client_id or not secret_key:
        raise SystemExit(
            "Missing credentials. Pass --client-id and --secret-key\n"
            "or set env FYERS_CLIENT_ID / FYERS_SECRET_KEY.\n"
            "Get them: https://myaccount.fyers.in > API > Create App"
        )
    try:
        from fyers_apiv3 import fyersModel
    except ImportError as exc:
        raise SystemExit("fyers-apiv3 not installed. Run: python -m pip install fyers-apiv3") from exc

    session = fyersModel.SessionModel(
        client_id=client_id,
        secret_key=secret_key,
        redirect_uri=args.redirect_uri,
        response_type="code",
        grant_type="authorization_code",
    )
    auth_url = session.generate_authcode()
    print("\n1) Open this URL, log in to Fyers and approve access:\n")
    print(auth_url)
    print("\n2) After login you land on the redirect URI. Copy the auth_code from the URL")
    print("   (the part after ?auth_code= ... up to the next &).\n")

    auth_code = args.auth_code.strip()
    if not auth_code:
        try:
            auth_code = input("Paste auth_code here: ").strip()
        except EOFError:
            raise SystemExit("No auth_code provided.")
    if not auth_code:
        raise SystemExit("Empty auth_code.")

    session.set_token(auth_code)
    try:
        response = session.generate_token()
    except Exception as exc:
        raise SystemExit(f"Token exchange failed: {exc}") from exc
    token = (response or {}).get("access_token") if isinstance(response, dict) else None
    if not token:
        safe = {k: v for k, v in (response or {}).items() if k not in ("access_token", "refresh_token")} \
            if isinstance(response, dict) else {}
        raise SystemExit(f"No access_token returned: {safe}")

    path = save_token(client_id, token)
    print(f"\nAccess token saved to {path}")
    print("Now run:  python main.py")
    print("(Token expires daily - rerun auth.py each trading day.)")
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass


if __name__ == "__main__":
    main()
