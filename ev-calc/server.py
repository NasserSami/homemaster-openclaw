#!/usr/bin/env python3
"""Static server for example.com plus GET /api/gas and GET /api/car.

/api/car returns the Tucson's EV battery % and EV range from Home Assistant.


/api/gas scrapes GasBuddy on demand (scripts/gasbuddy_update.py) when the page is
opened or refreshed. A 10-minute cooldown and a lock stop repeat refreshes, or
strangers on the public URL, from hammering GasBuddy or the Beelink.
"""
import csv, functools, http.server, json, os, subprocess, threading, time, urllib.request

ROOT = os.path.dirname(os.path.abspath(__file__))
CAR_LOG = os.path.expanduser("~/.openclaw/workspace/state/car_log.csv")
GAS = os.path.join(ROOT, "gas.json")
UPDATER = os.path.expanduser("~/.openclaw/workspace/scripts/gasbuddy_update.py")
COOLDOWN_S = 600
HA_URL = "http://192.168.1.x:8123"
lock = threading.Lock()
last_try = 0.0


def refresh():
    """Scrape unless gas.json (or the last attempt) is fresher than the cooldown. Returns an error string or None."""
    global last_try
    with lock:  # concurrent requests wait for the one scrape in progress
        age = time.time() - os.path.getmtime(GAS) if os.path.exists(GAS) else 1e9
        if age < COOLDOWN_S or time.time() - last_try < COOLDOWN_S:
            return None
        last_try = time.time()
        p = subprocess.run(["/usr/bin/python3", UPDATER], capture_output=True, text=True, timeout=180)
        return None if p.returncode == 0 else (p.stderr.strip() or "scrape failed")[-200:]


def ha_token():
    # Read from the OpenClaw env file at request time; never logged or returned.
    with open(os.path.expanduser("~/.openclaw/.env")) as f:
        for line in f:
            if line.startswith("HA_TOKEN="):
                return line.split("=", 1)[1].strip().strip('"\'')
    return ""


CAR_SENSORS = (  # key returned to the page -> Home Assistant entity (Hyundai Bluelink integration)
    ("soc", "sensor.tucson_ev_battery_level"),               # EV battery gauge %
    ("range_km", "sensor.tucson_ev_range"),                  # car's EV range estimate
    ("fuel_pct", "sensor.tucson_fuel_level"),                # fuel gauge %
    ("fuel_range_km", "sensor.tucson_fuel_driving_range"),   # car's gas range estimate
    ("charge_min", "sensor.tucson_estimated_charge_duration"),       # time to full on the charger it's plugged into
    ("l2_min", "sensor.tucson_estimated_station_charge_duration"),   # time to full on a Level 2 station
    ("plugged", "binary_sensor.tucson_ev_battery_plug"),
    ("charging", "binary_sensor.tucson_ev_battery_charge"),
)


def car():
    """Only these charging/range numbers and the reading time leave this box (no location, VIN or locks)."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    out = {}
    for key, ent in CAR_SENSORS:
        req = urllib.request.Request(f"{HA_URL}/api/states/{ent}", headers={"Authorization": "Bearer " + ha_token()})
        st = json.load(opener.open(req, timeout=8))["state"]
        if ent.startswith("binary_sensor."):
            out[key] = {"on": True, "off": False}.get(st)
        else:
            try:
                out[key] = float(st)
            except ValueError:
                out[key] = None
    # Bluelink pushes all sensors together; this one says when the car last reported.
    req = urllib.request.Request(f"{HA_URL}/api/states/sensor.tucson_last_updated_at", headers={"Authorization": "Bearer " + ha_token()})
    out["updated"] = json.load(opener.open(req, timeout=8))["state"]
    out["last_good"] = last_good()
    return out


def last_good():
    """Latest logged reading with enough battery above the 19% reserve to measure EV range from
    (scripts/car_log.py writes the log). Lets the page keep the car's range when it's near empty."""
    try:
        with open(CAR_LOG) as f:
            rows = [r for r in csv.DictReader(f) if float(r["soc"]) >= 27 and float(r["ev_range_km"]) > 0]
    except (OSError, ValueError, KeyError):
        return None
    if not rows:
        return None
    r = rows[-1]
    return {"soc": float(r["soc"]), "range_km": float(r["ev_range_km"]), "updated": r["updated"]}


class Handler(http.server.SimpleHTTPRequestHandler):
    def send_json(self, data, code=200):
        body = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/server.py":
            return self.send_error(404)
        if path == "/api/car":
            try:
                return self.send_json(car())
            except Exception:
                return self.send_json({"error": "Home Assistant unavailable"}, 503)
        if path != "/api/gas":
            return super().do_GET()
        err = refresh()
        try:
            with open(GAS) as f:
                data = json.load(f)
        except (OSError, ValueError):
            data = {}
        if err:
            data["error"] = err
        self.send_json(data, 200 if data.get("average") else 503)

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 8096), functools.partial(Handler, directory=ROOT))
    srv.serve_forever()
