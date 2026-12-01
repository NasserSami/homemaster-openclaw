#!/usr/bin/env python3
"""
Nightly August token freshness check.
Re-validates the cached August API token before it silently expires and
blocks the 72h PIN automation. Wraps august_revalidate.py; alerts Sami via
Telegram only when something actually happened (revalidated, or failed) —
silent when the token was already fresh.
"""

import json
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
ENV_FILE = "/home/user/.openclaw/.env"
TELEGRAM_CHAT_ID = "<TELEGRAM_CHAT_ID>"


def get_telegram_token():
    env = Path(ENV_FILE).read_text()
    m = re.search(r"TELEGRAM_BOT_TOKEN=(.+)", env)
    return m.group(1).strip() if m else None


def send_telegram(text):
    token = get_telegram_token()
    if not token:
        return
    body = json.dumps({"chat_id": TELEGRAM_CHAT_ID, "text": text}).encode()
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data=body, headers={"Content-Type": "application/json"}, method="POST",
    )
    try:
        urllib.request.urlopen(req, timeout=10)
    except Exception:
        pass


def main():
    result = subprocess.run(
        [sys.executable, str(SCRIPT_DIR / "august_revalidate.py")],
        capture_output=True, text=True, timeout=120,
    )
    out = result.stdout.strip()
    err = result.stderr.strip()

    if result.returncode == 0 and "ALREADY_AUTHENTICATED" in out:
        print("Token already fresh, no action needed.")
        return 0

    if result.returncode == 0 and "SUCCESS" in out:
        msg = "🔑 August token was about to expire — nightly check re-validated it automatically. No action needed."
        print(msg)
        send_telegram(msg)
        return 0

    msg = f"⚠️ Nightly August token check FAILED — PIN automation may be blocked.\n{err or out}"
    print(msg)
    send_telegram(msg)
    return 1


if __name__ == "__main__":
    sys.exit(main())
