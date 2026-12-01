#!/usr/bin/env python3
"""
Airbnb calendar watcher — runs every 15 min via cron.
Polls HA rental_control sensors (event_0..4), diffs against saved state,
sends Telegram alerts for new bookings and cancellations, refreshes dashboard.
"""

import json
import os
import sys
import urllib.request
from datetime import datetime, timezone

HA_URL = "http://ha:8123"
HA_TOKEN = os.environ.get("HA_TOKEN") or open("/home/user/.openclaw/.env").read()
AIRBNB_CALENDAR_ENTITY = "calendar.rental_control_airbnb_calendar"

STATE_FILE = "/home/user/.airbnb_calendar_state.json"
DASHBOARD_COLLECT = "/home/user/.openclaw/workspace/bookings-dashboard/collect.py"
TELEGRAM_CHAT_ID = "<TELEGRAM_CHAT_ID>"
NUM_EVENT_SLOTS = 5


def get_ha_token():
    token = os.environ.get("HA_TOKEN")
    if token:
        return token.strip()
    try:
        env = open("/home/user/.openclaw/.env").read()
        for line in env.splitlines():
            if line.startswith("HA_TOKEN="):
                return line.split("=", 1)[1].strip()
    except Exception:
        pass
    return None


def get_telegram_token():
    try:
        env = open("/home/user/.openclaw/.env").read()
        for line in env.splitlines():
            if line.startswith("TELEGRAM_BOT_TOKEN="):
                return line.split("=", 1)[1].strip()
    except Exception:
        pass
    return None


def send_telegram(text):
    token = get_telegram_token()
    if not token:
        print("WARNING: no Telegram token found")
        return
    body = json.dumps({"chat_id": TELEGRAM_CHAT_ID, "text": text}).encode()
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data=body,
        headers={"Content-Type": "application/json"},
    )
    try:
        urllib.request.urlopen(req, timeout=15)
    except Exception as e:
        print(f"Telegram send failed: {e}")


def ha_get(path):
    token = get_ha_token()
    req = urllib.request.Request(
        f"{HA_URL}{path}",
        headers={"Authorization": f"Bearer {token}"},
    )
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read())


def fetch_airbnb_events():
    """Return a dict of uid -> booking info for all currently visible events.

    Raises RuntimeError if every slot fetch failed (e.g. HA is down/unreachable),
    so callers don't mistake a fully-failed poll for "zero active bookings" and
    wipe out saved state.
    """
    events = {}
    failures = 0
    for i in range(NUM_EVENT_SLOTS):
        try:
            s = ha_get(f"/api/states/sensor.rental_control_airbnb_calendar_event_{i}")
        except Exception as e:
            print(f"  Failed to fetch event_{i}: {e}")
            failures += 1
            continue
        state = s.get("state", "")
        if not state or "No reservation" in state or state == "unavailable":
            continue
        a = s.get("attributes", {})
        uid = a.get("uid")
        if not uid:
            continue
        events[uid] = {
            "uid": uid,
            "slot_name": a.get("slot_name", ""),
            "start": a.get("start", ""),
            "end": a.get("end", ""),
            "last_four": a.get("last_four", ""),
            "reservation_url": a.get("reservation_url", ""),
            "state": state,
        }
    if failures == NUM_EVENT_SLOTS:
        raise RuntimeError(f"all {NUM_EVENT_SLOTS} slot fetches failed; HA likely unreachable")
    return events


def fetch_all_calendar_uids():
    """Full iCal feed has no 5-event cap, unlike the rental_control sensor slots
    (NUM_EVENT_SLOTS). Used to confirm a uid that dropped out of the 5 slots is
    actually gone from Airbnb, not just pushed past slot 4 by a newer booking with
    an earlier check-in."""
    now = datetime.now(timezone.utc)
    start = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    end = (now.replace(year=now.year + 1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        events = ha_get(
            f"/api/calendars/{AIRBNB_CALENDAR_ENTITY}?start={start}&end={end}"
        )
    except Exception as e:
        print(f"  ! Failed to fetch full calendar: {e}")
        return None
    return {e["uid"] for e in events if e.get("uid")}


def load_state():
    if os.path.exists(STATE_FILE):
        try:
            return json.loads(open(STATE_FILE).read())
        except Exception:
            pass
    return {"bookings": {}}


def save_state(state):
    with open(STATE_FILE, "w") as f:
        json.dump(state, f, indent=2)
    os.chmod(STATE_FILE, 0o600)


def fmt_date(iso):
    """Format ISO datetime to readable 'Mon Aug 7' style."""
    try:
        dt = datetime.fromisoformat(iso)
        return dt.strftime("%a %b %-d")
    except Exception:
        return iso[:10] if iso else "?"


def refresh_dashboard():
    import subprocess
    r = subprocess.run(
        ["python3", DASHBOARD_COLLECT],
        capture_output=True,
        text=True,
        timeout=60,
    )
    if r.returncode != 0:
        print(f"Dashboard refresh failed: {r.stderr or r.error}")
    else:
        print("Dashboard refreshed.")


def main():
    et_now = datetime.now(tz=timezone.utc).astimezone(
        __import__("zoneinfo").ZoneInfo("America/Toronto")
    ).strftime("%Y-%m-%d %H:%M:%S ET")
    print(f"[{et_now}] Checking Airbnb calendar...")

    try:
        current = fetch_airbnb_events()
    except Exception as e:
        msg = f"⚠️ Airbnb monitor: failed to fetch HA calendar — {e}"
        print(msg)
        send_telegram(msg)
        sys.exit(1)

    print(f"  HA reports {len(current)} active booking(s).")

    state = load_state()
    previous = state.get("bookings", {})

    new_uids = set(current) - set(previous)
    dropped_uids = set(previous) - set(current)

    # A uid missing from the 5 sensor slots isn't necessarily cancelled — it may
    # have just been pushed past slot 4 by a newer booking with an earlier
    # check-in (NUM_EVENT_SLOTS caps rental_control's sensors at 5, the full
    # iCal feed doesn't). Only alert once it's also absent from the full calendar.
    cancelled_uids = dropped_uids
    if dropped_uids:
        all_uids = fetch_all_calendar_uids()
        if all_uids is None:
            print("  ! Could not verify full calendar; skipping cancellation check this run.")
            cancelled_uids = set()
        else:
            still_live = dropped_uids & all_uids
            cancelled_uids = dropped_uids - all_uids
            for uid in still_live:
                print(f"  Not cancelled, just out of the 5-slot window: {previous[uid]['slot_name']}")
                # Keep it in state so it isn't re-checked/re-alerted every run.
                current[uid] = previous[uid]

    changes = 0

    for uid in new_uids:
        b = current[uid]
        checkin = fmt_date(b["start"])
        checkout = fmt_date(b["end"])
        code = b["slot_name"]
        last4 = b["last_four"]
        url = b["reservation_url"]
        msg = (
            f"✅ Airbnb NEW BOOKING\n\n"
            f"Reservation: {code}\n"
            f"Check-in: {checkin}  →  Check-out: {checkout}\n"
            f"Phone (last 4): {last4}\n"
            f"{url}"
        )
        print(f"  NEW: {code} ({checkin} → {checkout})")
        send_telegram(msg)
        changes += 1

    for uid in cancelled_uids:
        b = previous[uid]
        checkin = fmt_date(b["start"])
        checkout = fmt_date(b["end"])
        code = b["slot_name"]
        last4 = b["last_four"]
        url = b["reservation_url"]
        msg = (
            f"🚫 Airbnb CANCELLATION\n\n"
            f"Reservation: {code}\n"
            f"Was: {checkin}  →  {checkout}\n"
            f"Phone (last 4): {last4}\n"
            f"{url}"
        )
        print(f"  CANCELLED: {code} ({checkin} → {checkout})")
        send_telegram(msg)
        changes += 1

    if changes == 0:
        print("  No changes.")
    else:
        refresh_dashboard()

    state["bookings"] = current
    state["last_run"] = datetime.now(tz=timezone.utc).isoformat()
    save_state(state)


if __name__ == "__main__":
    main()
