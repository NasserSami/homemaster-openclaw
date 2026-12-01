#!/usr/bin/env python3
"""Log the Tucson PHEV's Bluelink readings from Home Assistant and learn real consumption.

  car_log.py          append one row to state/car_log.csv if the car sent a new report (timer, every 30 min)
  car_log.py report   print what the log says so far: EV km per %, hybrid L/100km, charge speed

No model, no network beyond the LAN. The CSV stays outside ev-calc/ so the public site never serves it.
"""
import csv, json, os, sys, urllib.request
from datetime import datetime

LOG = os.path.expanduser("~/.openclaw/workspace/state/car_log.csv")
HA_URL = "http://192.168.1.x:8123"
TANK_L = 42.0   # Tucson PHEV fuel tank
BUF = 19        # EV range hits 0 km at ~19% battery (rest is kept for hybrid mode)
FIELDS = ("updated", "odo_km", "soc", "ev_range_km", "fuel_pct", "fuel_range_km", "plugged", "charging")
SENSORS = (
    ("odo_km", "sensor.tucson_odometer"),
    ("soc", "sensor.tucson_ev_battery_level"),
    ("ev_range_km", "sensor.tucson_ev_range"),
    ("fuel_pct", "sensor.tucson_fuel_level"),
    ("fuel_range_km", "sensor.tucson_fuel_driving_range"),
    ("plugged", "binary_sensor.tucson_ev_battery_plug"),
    ("charging", "binary_sensor.tucson_ev_battery_charge"),
)


def ha_state(opener, token, ent):
    req = urllib.request.Request(f"{HA_URL}/api/states/{ent}", headers={"Authorization": "Bearer " + token})
    return json.load(opener.open(req, timeout=10))["state"]


def log():
    with open(os.path.expanduser("~/.openclaw/.env")) as f:
        token = next(l.split("=", 1)[1].strip().strip('"\'') for l in f if l.startswith("HA_TOKEN="))
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    row = {"updated": ha_state(opener, token, "sensor.tucson_last_updated_at")}
    for key, ent in SENSORS:
        row[key] = ha_state(opener, token, ent)
    if any(v in ("unknown", "unavailable") for v in row.values()):
        return  # Bluelink offline; try again next run
    rows = read()
    if rows and rows[-1]["updated"] == row["updated"]:
        return  # car hasn't reported since the last row
    new = not os.path.exists(LOG)
    with open(LOG, "a", newline="") as f:
        w = csv.DictWriter(f, FIELDS)
        if new:
            w.writeheader()
        w.writerow(row)


def read():
    if not os.path.exists(LOG):
        return []
    with open(LOG) as f:
        return list(csv.DictReader(f))


def report():
    rows = read()
    if len(rows) < 2:
        print(f"Only {len(rows)} reading(s) so far; nothing to learn yet.")
        return
    ev_km = ev_pct = gas_km = gas_pct = ch_pct = ch_h = mixed_km = 0.0
    for a, b in zip(rows, rows[1:]):
        km = float(b["odo_km"]) - float(a["odo_km"])
        dsoc = float(a["soc"]) - float(b["soc"])
        dfuel = float(a["fuel_pct"]) - float(b["fuel_pct"])
        hours = (datetime.fromisoformat(b["updated"]) - datetime.fromisoformat(a["updated"])).total_seconds() / 3600
        if km <= 0:
            # Parked: if it charged the whole gap, measure charging speed (% per hour)
            if a["charging"] == b["charging"] == "on" and dsoc < 0 and 0 < hours < 12:
                ch_pct += -dsoc
                ch_h += hours
            continue
        if dfuel < 0 or dsoc < 0:
            continue  # refuelled or charged during the gap
        if dfuel == 0 and float(b["soc"]) >= BUF:
            ev_km += km; ev_pct += dsoc          # pure electric stretch
        elif float(a["soc"]) <= BUF + 1:
            gas_km += km; gas_pct += dfuel       # battery at reserve: hybrid driving
        else:
            mixed_km += km                       # both used; can't split reliably
    first, last = rows[0]["updated"][:10], rows[-1]["updated"][:10]
    print(f"Tucson log: {len(rows)} readings, {first} to {last}, odometer {rows[0]['odo_km']} -> {rows[-1]['odo_km']} km")
    if ev_pct >= 10:
        per = ev_km / ev_pct
        print(f"EV: {ev_km:.0f} km on {ev_pct:.0f}% battery = {per:.2f} km per %, about {per * (100 - BUF):.0f} km per full charge")
    else:
        print(f"EV: not enough electric-only driving yet ({ev_km:.0f} km, {ev_pct:.0f}%)")
    if gas_pct >= 5:
        print(f"Hybrid: {gas_km:.0f} km on {gas_pct:.0f}% of the tank = {gas_pct / 100 * TANK_L / gas_km * 100:.1f} L/100km")
    else:
        print(f"Hybrid: not enough gas driving yet ({gas_km:.0f} km, {gas_pct:.0f}% tank; gauge moves in 1% = 0.42 L steps)")
    if ch_h >= 1:
        rate = ch_pct / ch_h
        print(f"Charging: {rate:.0f}% per hour, so {BUF}% -> 100% takes about {(100 - BUF) / rate:.1f} h")
    if mixed_km:
        print(f"({mixed_km:.0f} km mixed EV+gas driving skipped)")


if __name__ == "__main__":
    report() if sys.argv[1:] == ["report"] else log()
