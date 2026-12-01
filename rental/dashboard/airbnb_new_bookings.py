#!/usr/bin/env python3
"""
Dedup layer for Airbnb "new booking" alerts.

Airbnb has no ledger equivalent to ~/.booking_cancelled_ids.json for
Booking.com — every raw read of the HA Airbnb calendar looks the same whether
a reservation was made five minutes or five months ago, so anything that
naively announces "new booking" on every scan re-announces old ones forever.

This reads the current Airbnb confirmation codes out of ~/.bookings_dashboard.json
(written by collect.py), diffs them against ~/.airbnb_seen_ids.json, prints any
codes that are genuinely new, and updates the ledger so they aren't reported
again.

Usage: python3 airbnb_new_bookings.py
Prints one confirmation code per line for each booking not seen before.
Run collect.py first so the dashboard snapshot is current.
"""
import json
from datetime import datetime, timezone
from pathlib import Path

DASHBOARD_FILE = Path.home() / ".bookings_dashboard.json"
SEEN_FILE = Path.home() / ".airbnb_seen_ids.json"


def load_json(path, default):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return default


def main():
    snapshot = load_json(DASHBOARD_FILE, {})
    current_codes = {
        b["confirmation"] for b in snapshot.get("bookings", [])
        if b.get("platform") == "Airbnb" and b.get("confirmation")
    }

    ledger = load_json(SEEN_FILE, {"seen": []})
    seen = set(ledger.get("seen", []))

    new_codes = sorted(current_codes - seen)

    ledger["seen"] = sorted(seen | current_codes)
    ledger["updatedAt"] = datetime.now(timezone.utc).isoformat()
    SEEN_FILE.write_text(json.dumps(ledger, indent=2))
    SEEN_FILE.chmod(0o600)

    for code in new_codes:
        print(code)


if __name__ == "__main__":
    main()
