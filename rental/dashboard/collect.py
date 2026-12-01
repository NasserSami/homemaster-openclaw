#!/usr/bin/env python3
"""
Builds the unified bookings snapshot the dashboard serves.

Sources, in order of trust:
  1. Home Assistant Airbnb iCal calendar  — authoritative Airbnb dates (live)
  2. Gmail Airbnb reservation confirmations — real Airbnb guest names (iCal only
     ever says "Airbnb Reserved")
  3. ~/.bookings_raw.json                  — live Booking.com reservations (with
     cancellation status) + inbox text, written each morning by
     playwright/booking_automation.js
  4. ~/.booking_reservation_cache.json     — fallback Booking.com guest/dates, and
     the only source of guest phone numbers

Guest messages exist for Booking.com only. Airbnb message threads are not
reachable without a logged-in Airbnb session — see README.md.

Usage: python3 collect.py  → writes ~/.bookings_dashboard.json
"""
import json
import os
import re
import subprocess
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

HA_URL = "http://ha:8123"
AIRBNB_CALENDAR = "calendar.rental_control_airbnb_calendar"
GATEWAY = "http://localhost:18789/v1/chat/completions"

RAW_FILE = Path.home() / ".bookings_raw.json"
STATUS_FILE = Path.home() / ".booking_res_status.json"
CACHE_FILE = Path.home() / ".booking_reservation_cache.json"
CANCELLED_FILE = Path.home() / ".booking_cancelled_ids.json"
OUT_FILE = Path.home() / ".bookings_dashboard.json"

HORIZON_DAYS = 240


def env_var(key, path="/home/user/.config/openclaw/gateway.env"):
    try:
        for line in Path(path).read_text().splitlines():
            if line.startswith(f"{key}="):
                return line.split("=", 1)[1].strip()
    except OSError:
        pass
    return None


def gateway_token():
    try:
        cfg = json.loads((Path.home() / ".openclaw/openclaw.json").read_text())
        return cfg.get("gateway", {}).get("auth", {}).get("token")
    except (OSError, ValueError):
        return env_var("OPENCLAW_GATEWAY_TOKEN")


def get_json(url, headers=None, timeout=20):
    req = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def load_json(path, default):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return default


# ── Airbnb ────────────────────────────────────────────────────────────────────

def airbnb_events():
    token = env_var("HA_TOKEN")
    if not token:
        return []
    start = datetime.now(timezone.utc) - timedelta(days=2)
    end = datetime.now(timezone.utc) + timedelta(days=HORIZON_DAYS)
    url = (
        f"{HA_URL}/api/calendars/{AIRBNB_CALENDAR}"
        f"?start={start.strftime('%Y-%m-%dT%H:%M:%SZ')}"
        f"&end={end.strftime('%Y-%m-%dT%H:%M:%SZ')}"
    )
    try:
        events = get_json(url, {"Authorization": f"Bearer {token}"})
    except Exception as e:
        print(f"  ! Airbnb calendar unavailable: {e}", file=sys.stderr)
        return []

    out = []
    for e in events:
        desc = e.get("description") or ""
        code = re.search(r"/details/(\w+)", desc)
        last4 = re.search(r"Last 4 Digits\)\s*:\s*(\d{4})", desc)
        url_m = re.search(r"(https://\S+)", desc)
        out.append({
            "platform": "Airbnb",
            "guest": None,  # filled from Gmail below
            "checkin": (e["start"].get("dateTime") or e["start"].get("date"))[:10],
            "checkout": (e["end"].get("dateTime") or e["end"].get("date"))[:10],
            "confirmation": code.group(1) if code else None,
            "phoneLast4": last4.group(1) if last4 else None,
            "url": url_m.group(1).strip() if url_m else None,
            "notes": [],
        })
    return out


def airbnb_guest_names():
    """Airbnb reservation-confirmation emails carry the real guest name and an
    arrival date; the iCal feed never does. Returns [(name, month, day)].

    gog lives in ~/.local/bin, which is not on cron's PATH — always call it by
    absolute path or names silently vanish from the 9am run."""
    gog = Path.home() / ".local/bin/gog"
    if not gog.exists():
        print(f"  ! gog not found at {gog}", file=sys.stderr)
        return []

    # gog's token store is an encrypted keyring; without GOG_KEYRING_PASSWORD it
    # reports "missing --account" and returns nothing. Cron does not inherit it.
    env = dict(os.environ)
    if not env.get("GOG_KEYRING_PASSWORD"):
        pw = env_var("GOG_KEYRING_PASSWORD", Path.home() / ".openclaw/.env")
        if pw:
            env["GOG_KEYRING_PASSWORD"] = pw
        else:
            print("  ! GOG_KEYRING_PASSWORD unavailable; skipping name lookup",
                  file=sys.stderr)
            return []

    try:
        r = subprocess.run(
            [str(gog), "gmail", "search",
             # in:anywhere: these emails routinely end up in Trash (unclear why —
             # no filter does it, see README) and a plain search excludes Trash by
             # default, which silently dropped most guest names.
             "from:airbnb.com subject:(Reservation confirmed) newer_than:365d in:anywhere",
             "--max", "60"],
            capture_output=True, text=True, timeout=60,
            cwd=str(Path.home()), env=env,
        )
    except Exception as e:
        print(f"  ! Gmail lookup failed: {e}", file=sys.stderr)
        return []

    names = []
    for line in r.stdout.splitlines():
        m = re.search(r"Reservation confirmed\s*-\s*(.+?)\s+arrives\s+(\w{3})\s+(\d{1,2})", line)
        if m:
            names.append((m.group(1).strip(), m.group(2), int(m.group(3))))
    return names


def airbnb_alteration_codes():
    """Guest names keyed by confirmation code, from "reservation change was
    accepted" emails.

    A modification (date change, etc.) shifts the calendar's arrival day, which
    breaks the month/day join in attach_airbnb_names — the booking silently
    reverts to the "Airbnb guest" placeholder even though Airbnb already told us
    who it is. The confirmation code in this email's itinerary link is the same
    code airbnb_events() already extracts from the iCal description via
    `/details/(\\w+)`, and it stays stable across modifications, so it's used as
    the join key here instead. Requires one `gmail read` per message (unlike the
    subject-only parse above) because the code only appears in the body."""
    gog = Path.home() / ".local/bin/gog"
    if not gog.exists():
        return {}

    env = dict(os.environ)
    if not env.get("GOG_KEYRING_PASSWORD"):
        pw = env_var("GOG_KEYRING_PASSWORD", Path.home() / ".openclaw/.env")
        if pw:
            env["GOG_KEYRING_PASSWORD"] = pw
        else:
            return {}

    try:
        r = subprocess.run(
            [str(gog), "gmail", "search",
             "from:airbnb.com subject:(reservation change) newer_than:365d in:anywhere",
             "--plain", "--max", "30"],
            capture_output=True, text=True, timeout=60,
            cwd=str(Path.home()), env=env,
        )
    except Exception as e:
        print(f"  ! Alteration email search failed: {e}", file=sys.stderr)
        return {}

    msg_ids = [line.split("\t", 1)[0] for line in r.stdout.splitlines()
               if line and not line.startswith(("ID", "#"))]

    codes = {}
    for msg_id in msg_ids:
        try:
            body = subprocess.run(
                [str(gog), "gmail", "read", msg_id],
                capture_output=True, text=True, timeout=30,
                cwd=str(Path.home()), env=env,
            ).stdout
        except Exception as e:
            print(f"  ! Could not read alteration email {msg_id}: {e}", file=sys.stderr)
            continue
        name_m = re.search(r"^([A-Z][A-Z .&'-]+) AGREED TO CHANGE THEIR RESERVATION",
                            body, re.M)
        code_m = re.search(r"/details/(\w+)", body)
        if name_m and code_m:
            codes[code_m.group(1)] = name_m.group(1).strip().title()
    return codes


MONTHS = {m: i for i, m in enumerate(
    ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
     "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], start=1)}


def attach_airbnb_names(bookings, names, alteration_codes=None):
    """Match confirmation emails to calendar entries.

    Confirmation code (from alteration_codes) is checked first since it survives
    date changes; arrival month/day (from `names`) is the fallback for bookings
    that were never modified."""
    alteration_codes = alteration_codes or {}
    for b in bookings:
        if b["platform"] != "Airbnb":
            continue
        code = b.get("confirmation")
        if code and code in alteration_codes:
            b["guest"] = alteration_codes[code]

    for name, mon_abbr, day in names:
        mon = MONTHS.get(mon_abbr)
        if not mon:
            continue
        for b in bookings:
            if b["platform"] != "Airbnb" or b["guest"]:
                continue
            ci = datetime.strptime(b["checkin"], "%Y-%m-%d")
            if ci.month == mon and ci.day == day:
                b["guest"] = name
                break
    for b in bookings:
        if b["platform"] == "Airbnb" and not b["guest"]:
            b["guest"] = "Airbnb guest"
    return bookings


# ── Booking.com ───────────────────────────────────────────────────────────────

def status_feed():
    """Live extranet reservations, newest of the two feeds that carry them.

    RAW_FILE is written by the 9am job; STATUS_FILE by manual runs of
    playwright/booking_res_status.js. Both hold the same reservation shape."""
    candidates = []
    for path in (RAW_FILE, STATUS_FILE):
        d = load_json(path, {})
        if d.get("reservations"):
            candidates.append((d.get("generatedAt") or "", d))
    if not candidates:
        return None
    return max(candidates, key=lambda c: c[0])[1]


def cancelled_ledger(feed):
    """Remembered cancelled reservation IDs.

    The extranet lists cancelled bookings alongside live ones and
    ~/.booking_reservation_cache.json is append-only — written once from the "New
    booking!" email and never pruned — so without this the dashboard shows a
    cancelled stay next to the real guest booked for the same dates.

    Kept as a growing union so the cache fallback below stays correct on days the
    live scrape fails. A reservation that Booking.com stops listing entirely will
    never be un-cancelled, which is the safe direction to be wrong in."""
    known = set(load_json(CANCELLED_FILE, {}).get("cancelled", []))
    if feed:
        known |= {
            r["resId"] for r in feed["reservations"]
            if r.get("status") == "cancelled" and r.get("resId")
        }
        try:
            CANCELLED_FILE.write_text(json.dumps({
                "updatedAt": datetime.now(timezone.utc).isoformat(),
                "cancelled": sorted(known),
            }, indent=2))
            CANCELLED_FILE.chmod(0o600)
        except OSError as e:
            print(f"  ! Could not persist cancelled IDs: {e}", file=sys.stderr)
    return known


def booking_com_bookings():
    today = datetime.now().date()
    horizon = today + timedelta(days=HORIZON_DAYS)
    cache = load_json(CACHE_FILE, {})
    feed = status_feed()
    cancelled = cancelled_ledger(feed)

    def in_window(ci, co):
        return not (co < today or ci > horizon)

    def parse(ci, co):
        return (datetime.strptime(ci, "%Y-%m-%d").date(),
                datetime.strptime(co, "%Y-%m-%d").date())

    out = []
    if feed:
        # Preferred path: the live table knows about reservations the cache never
        # saw, and carries real guest names where the cache only has a placeholder.
        if feed.get("reservationsError"):
            print(f"  ! feed parse warning: {feed['reservationsError']}", file=sys.stderr)
        for r in feed["reservations"]:
            res_id = r.get("resId")
            if not res_id or r.get("status") == "cancelled" or res_id in cancelled:
                continue
            try:
                ci, co = parse(r["checkin"], r["checkout"])
            except (KeyError, ValueError, TypeError):
                continue
            if not in_window(ci, co):
                continue
            out.append({
                "platform": "Booking.com",
                "guest": r.get("guest") or "Booking.com guest",
                "checkin": r["checkin"],
                "checkout": r["checkout"],
                "confirmation": res_id,
                # Only the cache has phone numbers; the reservation table omits them.
                "phoneLast4": (cache.get(res_id, {}).get("phone") or "")[-4:] or None,
                "occupancy": r.get("occupancy"),
                "url": None,
                "notes": [],
            })
        print(f"  live feed: {len(out)} active, "
              f"{sum(1 for r in feed['reservations'] if r.get('status') == 'cancelled')} cancelled")
        return out

    # Fallback: no live scrape available (first run, or the morning job failed).
    print("  ! no live reservation feed; falling back to append-only cache",
          file=sys.stderr)
    for res_id, r in cache.items():
        if res_id in cancelled:
            continue
        try:
            ci, co = parse(r["checkin"], r["checkout"])
        except (KeyError, ValueError, TypeError):
            continue
        if not in_window(ci, co):
            continue
        out.append({
            "platform": "Booking.com",
            "guest": r.get("guestName") or "Booking.com guest",
            "checkin": r["checkin"],
            "checkout": r["checkout"],
            "confirmation": res_id,
            "phoneLast4": (r.get("phone") or "")[-4:] or None,
            "url": None,
            "notes": [],
        })
    return out


# ── notes ─────────────────────────────────────────────────────────────────────

NOTES_PROMPT = """You are summarising guest correspondence for a short-term rental host.

Below is the raw Booking.com extranet inbox text, followed by a list of upcoming
bookings. For each booking that has RELEVANT correspondence in the inbox, write a
one-or-two sentence note capturing what the guest asked for or needs (early
check-in, late checkout, parking, extra guests, questions awaiting a reply, etc).

Return STRICT JSON only, no prose, no code fences:
{"notes": [{"confirmation": "<confirmation id>", "note": "<summary>", "needsReply": true|false}]}

Only include bookings that genuinely appear in the inbox text. If none match,
return {"notes": []}.

== INBOX TEXT ==
%(inbox)s

== UPCOMING BOOKINGS ==
%(bookings)s
"""


def generate_notes(bookings, inbox_text):
    token = gateway_token()
    if not token or not inbox_text.strip():
        return {}

    listing = "\n".join(
        f'- {b["confirmation"]}: {b["guest"]} ({b["platform"]}) '
        f'{b["checkin"]} → {b["checkout"]}'
        for b in bookings if b.get("confirmation")
    )
    prompt = NOTES_PROMPT % {"inbox": inbox_text[:6000], "bookings": listing}
    body = json.dumps({
        "model": "openclaw",
        "max_tokens": 1500,
        "messages": [{"role": "user", "content": prompt}],
    }).encode()

    req = urllib.request.Request(GATEWAY, data=body, headers={
        "Content-Type": "application/json",
        "Authorization": f"Bearer {token}",
    })
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            content = json.loads(r.read().decode())["choices"][0]["message"]["content"]
    except Exception as e:
        print(f"  ! Note generation failed: {e}", file=sys.stderr)
        return {}

    content = re.sub(r"^```(?:json)?|```$", "", content.strip(), flags=re.M).strip()
    try:
        parsed = json.loads(content)
    except ValueError:
        print("  ! Note generation returned non-JSON", file=sys.stderr)
        return {}

    return {n["confirmation"]: n for n in parsed.get("notes", []) if n.get("confirmation")}


# ── assembly ──────────────────────────────────────────────────────────────────

def classify(b, today):
    ci = datetime.strptime(b["checkin"], "%Y-%m-%d").date()
    co = datetime.strptime(b["checkout"], "%Y-%m-%d").date()
    b["nights"] = (co - ci).days
    if ci <= today < co:
        b["status"] = "current"
    elif ci == today:
        b["status"] = "arriving"
    elif co == today:
        b["status"] = "departing"
    else:
        b["status"] = "upcoming"
    b["daysUntil"] = (ci - today).days
    return b


def main():
    today = datetime.now().date()
    raw = load_json(RAW_FILE, {})

    print("Collecting Airbnb calendar...")
    bookings = airbnb_events()
    print(f"  {len(bookings)} Airbnb events")

    print("Matching Airbnb guest names from Gmail...")
    bookings = attach_airbnb_names(
        bookings, airbnb_guest_names(), airbnb_alteration_codes())

    print("Collecting Booking.com reservations...")
    bcom = booking_com_bookings()
    print(f"  {len(bcom)} Booking.com reservations")
    bookings.extend(bcom)

    bookings = [classify(b, today) for b in bookings]
    bookings.sort(key=lambda b: b["checkin"])

    print("Generating guest notes...")
    notes = generate_notes(bookings, raw.get("inboxText", ""))
    for b in bookings:
        n = notes.get(b.get("confirmation"))
        if n:
            b["notes"] = [n["note"]]
            b["needsReply"] = bool(n.get("needsReply"))
    print(f"  {len(notes)} bookings with notes")

    snapshot = {
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "bookingFeedAt": raw.get("generatedAt"),
        "bookings": bookings,
        "counts": {
            "current": sum(1 for b in bookings if b["status"] == "current"),
            "upcoming": sum(1 for b in bookings if b["status"] == "upcoming"),
            "airbnb": sum(1 for b in bookings if b["platform"] == "Airbnb"),
            "bookingcom": sum(1 for b in bookings if b["platform"] == "Booking.com"),
        },
    }
    OUT_FILE.write_text(json.dumps(snapshot, indent=2))
    print(f"Wrote {OUT_FILE} ({len(bookings)} bookings)")


if __name__ == "__main__":
    main()
