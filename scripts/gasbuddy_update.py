#!/usr/bin/env python3
"""Refresh ev-calc/gas.json with regular-gas prices near home (home city).

Runs gasbuddy_fetch.js (stealth Chromium, Cloudflare blocks curl), keeps the closest
stations with a price posted in the last 24 h, and writes an average for the
Charge-or-Gas calculator. Run by ev-gas.timer. Zero model tokens.
"""
import json, os, subprocess, sys, tempfile
from datetime import datetime, timezone

HOME_LAT, HOME_LNG = float(os.environ.get("HOME_LAT", "43.65")), float(os.environ.get("HOME_LNG", "-79.38"))  # set to your own coordinates
PW_DIR = os.path.expanduser("~/playwright")
OUT = os.path.expanduser("~/.openclaw/workspace/ev-calc/gas.json")
MAX_MI = 1.5      # ~2.4 km radius
MAX_N = 8         # closest N fresh stations go into the average
MAX_AGE_H = 24

env = {k: v for k, v in os.environ.items() if k.upper() not in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY")}
p = subprocess.run(["/usr/bin/node", "gasbuddy_fetch.js", str(HOME_LAT), str(HOME_LNG)],
                   cwd=PW_DIR, env=env, capture_output=True, text=True, timeout=150)
if p.returncode != 0:
    sys.exit(f"gasbuddy_fetch failed rc={p.returncode}: {p.stderr.strip()[:300]}")

now = datetime.now(timezone.utc)
stations = []
for s in json.loads(p.stdout)["stations"]:
    try:
        dist = float(str(s.get("distance") or "99").rstrip("mi"))
    except ValueError:
        continue
    reg = next((x for x in s["prices"] if x["fuelProduct"] == "regular_gas"), None)
    best = None
    for kind in ("credit", "cash"):
        q = (reg or {}).get(kind) or {}
        if q.get("price") and q.get("postedTime"):
            best = q
            break
    if not best:
        continue
    posted = datetime.fromisoformat(best["postedTime"].replace("Z", "+00:00"))
    age_h = (now - posted).total_seconds() / 3600
    stations.append({
        "name": s["name"], "address": s["address"]["line1"], "km": round(dist * 1.609, 1),
        "price": round(best["price"] / 100, 3), "age_h": round(age_h, 1),
    })

stations.sort(key=lambda x: x["km"])
fresh = [s for s in stations if s["km"] <= MAX_MI * 1.609 and s["age_h"] <= MAX_AGE_H][:MAX_N]
if not fresh:
    sys.exit("no fresh nearby prices")
avg = sum(s["price"] for s in fresh) / len(fresh)
data = {
    "updated": now.isoformat(timespec="seconds"),
    "average": round(avg, 3),
    "cheapest": min(fresh, key=lambda x: x["price"]),
    "nearest": fresh[0],
    "stations": fresh,
}
fd, tmp = tempfile.mkstemp(dir=os.path.dirname(OUT))
with os.fdopen(fd, "w") as f:
    json.dump(data, f)
os.chmod(tmp, 0o644)
os.replace(tmp, OUT)
print(f"avg ${avg:.3f} from {len(fresh)} stations; nearest {fresh[0]['name']} ${fresh[0]['price']}")
