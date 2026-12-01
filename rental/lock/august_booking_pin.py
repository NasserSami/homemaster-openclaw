#!/usr/bin/env python3
"""
Booking.com → August Lock PIN automation.
Scrapes upcoming reservations from Booking.com, extracts guest phone numbers,
and loads the last 4 digits as a temporary PIN on the AirBnb August lock.
"""

import json
import os
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import requests

AUGUST_API = "https://api-production.august.com"
AUGUST_API_KEY = os.environ.get("AUGUST_API_KEY", "")
LOCK_ID = os.environ.get("AUGUST_LOCK_ID", "")
DRY_RUN = False  # set by --dry-run: print the plan, never touch the lock
SHOW = False     # set by --show: print every request body sent to August (stderr)
WAIT = False     # set by --wait: after loading, poll the lock until the PIN reports "loaded"
LOCAL_TZ = ZoneInfo("America/Toronto")
CHECKIN_TIME = (14, 0)    # 2:00 PM local on check-in day
CHECKOUT_TIME = (12, 30)  # 12:30 PM local on checkout day


def show(title, obj):
    """Print one labelled JSON block to stderr so stdout stays a single JSON result."""
    if SHOW:
        print(f"\n=== {title} ===\n{json.dumps(obj, indent=2)}", file=sys.stderr)


def to_utc_iso(value: str, hh: int, mm: int) -> str:
    """Accept a Booking.com date (YYYY-MM-DD) or a full ISO timestamp; return ISO UTC.
    Dates get the fixed local check-in/checkout time, converted with real DST rules."""
    v = value.strip()
    if len(v) == 10:
        local = datetime.strptime(v, "%Y-%m-%d").replace(hour=hh, minute=mm, tzinfo=LOCAL_TZ)
        return local.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    return v
VAULT_PATH = "/home/user/.credentials.vault"
VAULT_KEY = "/home/user/.vault_key"
TOKEN_CACHE = "/home/user/.august_token.json"


def load_vault():
    result = subprocess.run(
        ["openssl", "enc", "-aes-256-cbc", "-d", "-pbkdf2",
         "-in", VAULT_PATH, "-pass", f"file:{VAULT_KEY}"],
        capture_output=True, text=True
    )
    return json.loads(result.stdout)


def get_august_token():
    # Use cached token if available and not expired
    if os.path.exists(TOKEN_CACHE):
        with open(TOKEN_CACHE) as f:
            cached = json.load(f)
        token = cached.get("access_token", "")
        expires_at = cached.get("access_token_expires")
        if expires_at:
            try:
                exp = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
                if exp > datetime.now(timezone.utc):
                    return token
            except Exception:
                pass
    return refresh_august_token()


def refresh_august_token():
    from august.api import Api
    from august.authenticator import Authenticator, AuthenticationState
    vault = load_vault()
    creds = vault["august"]
    api = Api(timeout=20)
    auth = Authenticator(api, "email", creds["email"], creds["password"],
                         access_token_cache_file=TOKEN_CACHE)
    result = auth.authenticate()
    if result.state != AuthenticationState.AUTHENTICATED:
        raise RuntimeError(f"August auth failed: {result.state}")
    return result.access_token


def august_headers(token):
    return {
        "x-august-api-key": AUGUST_API_KEY,
        "x-kease-api-key": AUGUST_API_KEY,
        "Content-Type": "application/json",
        "Accept-Version": "0.0.1",
        "user-agent": "August/Luna-3.2-3.0.142 CFNetwork Darwin",
        "x-august-access-token": token,
    }


def get_existing_pins(token):
    resp = requests.get(f"{AUGUST_API}/locks/{LOCK_ID}/pins", headers=august_headers(token))
    resp.raise_for_status()
    return resp.json().get("loaded", [])


def create_guest_user(token, first_name, last_name):
    # August requires uppercase + lowercase + digit + special character
    pw = f"Guest@{uuid.uuid4().hex[:8].upper()}!a1"
    body = {"FirstName": first_name, "LastName": last_name, "password": pw, "unverified": True}
    show("Request 1 -> August API: POST /users (create guest)", {**body, "password": "<random, redacted>"})
    resp = requests.post(f"{AUGUST_API}/users", headers=august_headers(token), json=body)
    resp.raise_for_status()
    user_id = resp.json()["UserID"]
    show("Response 1 <- August API", {"UserID": user_id})
    return user_id


def _to_ms_iso(iso: str) -> str:
    """Ensure ISO datetime has milliseconds (August API requires .SSSZ format)."""
    iso = iso.strip()
    if iso.endswith("Z") and "." not in iso:
        iso = iso[:-1] + ".000Z"
    return iso


def load_pin(token, user_id, pin, first_name, last_name, checkin_iso, checkout_iso):
    checkin_iso = _to_ms_iso(checkin_iso)
    checkout_iso = _to_ms_iso(checkout_iso)
    access_times = f"DTSTART={checkin_iso};DTEND={checkout_iso}"
    body = {"commands": [{
        "action": "load",
        "pin": pin,
        "firstName": first_name,
        "lastName": last_name,
        "accessType": "temporary",
        "accessTimes": access_times,
        "augustUserID": user_id,
    }]}
    show("Request 2 -> August API: POST /locks/{lockId}/pins (load temporary PIN)", body)
    resp = requests.post(f"{AUGUST_API}/locks/{LOCK_ID}/pins", headers=august_headers(token), json=body)
    resp.raise_for_status()
    out = resp.json()
    show("Response 2 <- August API", {"transactionID": out.get("transactionID")})
    return out


def delete_pin(token, user_id):
    resp = requests.post(
        f"{AUGUST_API}/locks/{LOCK_ID}/pins",
        headers=august_headers(token),
        json={"commands": [{"action": "delete", "augustUserID": user_id, "accessType": "temporary"}]}
    )
    resp.raise_for_status()
    return resp.json()


def pin_already_exists(pins, last4):
    return any(p.get("pin") == last4 for p in pins)


def process_booking(booking: dict):
    """
    booking dict must contain:
      - guest_name: str (full name)
      - phone: str (guest phone number)
      - checkin: str (ISO 8601 UTC)
      - checkout: str (ISO 8601 UTC)
    checkin/checkout may also be plain Booking.com dates (YYYY-MM-DD); they get
    the fixed 2:00 PM / 12:30 PM local times.
    Returns dict with result info.
    """
    show("Input <- Booking.com reservation", booking)
    booking = {**booking,
               "checkin": to_utc_iso(booking["checkin"], *CHECKIN_TIME),
               "checkout": to_utc_iso(booking["checkout"], *CHECKOUT_TIME)}
    phone = booking["phone"].strip().replace(" ", "").replace("-", "").replace("(", "").replace(")", "")
    last4 = phone[-4:]
    if not last4.isdigit():
        return {"status": "error", "reason": f"Could not extract 4 digits from phone: {phone}"}

    name_parts = booking["guest_name"].strip().split()
    first_name = name_parts[0] if name_parts else "Guest"
    last_name = " ".join(name_parts[1:]) if len(name_parts) > 1 else "Booking"

    show("Derived access rule", {"pin": last4, "rule": "last 4 digits of guest phone",
                                 "firstName": first_name, "lastName": last_name,
                                 "access_start_utc": booking["checkin"], "access_end_utc": booking["checkout"]})

    if DRY_RUN:
        return {"status": "dry-run", "would_create_guest": f"{first_name} {last_name}",
                "pin": last4, "access_start": booking["checkin"], "access_end": booking["checkout"],
                "note": "no API calls made"}

    token = get_august_token()
    existing = get_existing_pins(token)

    if pin_already_exists(existing, last4):
        return {"status": "skipped", "reason": f"PIN {last4} already exists", "pin": last4}

    user_id = create_guest_user(token, first_name, last_name)
    result = load_pin(token, user_id, last4, first_name, last_name,
                      booking["checkin"], booking["checkout"])

    lock_state = None
    if WAIT:
        import time
        for _ in range(18):  # up to ~90 s for the lock to pick the PIN up
            entry = next((p for p in get_existing_pins(token) if p.get("userID") == user_id), None)
            lock_state = entry.get("state") if entry else None
            if lock_state == "loaded":
                break
            time.sleep(5)
        show("Lock read-back: GET /locks/{lockId}/pins", {"guest": f"{first_name} {last_name}",
                                                         "pin": last4, "state": lock_state})

    return {
        "status": "ok",
        "pin": last4,
        "guest": booking["guest_name"],
        "user_id": user_id,
        "transaction": result.get("transactionID"),
        "checkin": booking["checkin"],
        "checkout": booking["checkout"],
        **({"lock_state": lock_state} if WAIT else {}),
    }


def remove_pin_for_booking(booking: dict):
    """
    Remove a temporary PIN previously loaded for a booking.
    booking dict supports either:
      - phone: str  -> remove temporary PIN whose value == last4(phone)
      - pin:   str  -> remove temporary PIN whose value == pin (last 4 digits)
    Optional: checkin/checkout (ISO) used to disambiguate if multiple match.
    Returns dict with result info. Never deletes accessType="always" PINs.
    """
    target_last4 = None
    if booking.get("pin"):
        target_last4 = str(booking["pin"]).strip()[-4:]
    elif booking.get("phone"):
        phone = booking["phone"].strip().replace(" ", "").replace("-", "").replace("(", "").replace(")", "")
        target_last4 = phone[-4:]
    if not target_last4 or not target_last4.isdigit() or len(target_last4) != 4:
        return {"status": "error", "reason": "Need phone or pin (4 digits) to remove"}

    token = get_august_token()
    existing = get_existing_pins(token)

    # Match temporary PINs only (never touch "always" PINs like cleaner/backup)
    candidates = [p for p in existing
                  if p.get("pin") == target_last4
                  and p.get("accessType") == "temporary"]

    # Optional date disambiguation: pick the one whose access window contains/overlaps the booking
    if len(candidates) > 1 and booking.get("checkin"):
        ci = booking["checkin"]
        narrowed = [p for p in candidates if p.get("accessStartTime", "")[:10] == ci[:10]]
        if narrowed:
            candidates = narrowed

    if not candidates:
        return {"status": "not_found", "reason": f"No temporary PIN with last4 {target_last4}", "pin": target_last4}

    removed = []
    for p in candidates:
        user_id = p.get("userID")
        try:
            result = delete_pin(token, user_id)
            removed.append({"pin": target_last4, "user_id": user_id,
                            "transaction": result.get("transactionID"),
                            "firstName": p.get("firstName"), "lastName": p.get("lastName")})
        except Exception as e:
            removed.append({"pin": target_last4, "user_id": user_id, "error": str(e)})

    return {"status": "ok", "removed": removed, "pin": target_last4}


if __name__ == "__main__":
    # Modes:
    #   add (default):   python3 august_booking_pin.py [--show] [--wait] [--dry-run] '<json>'  (or JSON on stdin)
    #   remove:          python3 august_booking_pin.py --remove '<json>'
    args = sys.argv[1:]
    if "--dry-run" in args:
        DRY_RUN = True
    if "--show" in args:
        SHOW = True
    if "--wait" in args:
        WAIT = True
    args = [a for a in args if a not in ("--dry-run", "--show", "--wait")]
    action = "add"
    if args and args[0] == "--remove":
        action = "remove"
        args = args[1:]
    if args:
        booking = json.loads(args[0])
    else:
        booking = json.loads(sys.stdin.read())
    if action == "remove":
        result = remove_pin_for_booking(booking)
    else:
        result = process_booking(booking)
    print(json.dumps(result, indent=2))
