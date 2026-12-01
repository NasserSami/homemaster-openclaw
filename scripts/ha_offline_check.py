#!/usr/bin/env python3
"""Report Home Assistant devices that went offline since the last check.

A device counts as offline when every enabled, visible entity it owns is
`unavailable`. Entities with no device count on their own. Only devices that
are newly offline are printed; ones already reported stay silent until they
recover and drop again. Output is empty when nothing changed.

Usage:
  ha_offline_check.py          print new offline/recovered devices and record them
  ha_offline_check.py --peek   print the same, but do not record (quiet hours)
  ha_offline_check.py --list   print everything currently offline, record nothing
"""
import asyncio
import json
import os
import sys
import time

import websockets

HA_WS = "ws://ha:8123/api/websocket"
STATE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".ha_offline_state.json")
# Devices that go "unavailable" whenever they are powered off, so they never alert.
IGNORE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".ha_offline_ignore")
DEFAULT_IGNORE = ["[TV] ", "SmartThings Hub", "Living Room TV", "Bedroom TV"]
# Domains whose entities say nothing about a device being reachable.
SKIP_DOMAINS = {"update", "button", "scene", "script", "automation", "zone", "person", "sun", "weather", "tts", "stt", "conversation", "event", "todo", "calendar"}


async def fetch():
    async with websockets.connect(HA_WS, max_size=None, proxy=None) as ws:
        await ws.recv()
        await ws.send(json.dumps({"type": "auth", "access_token": os.environ["HA_TOKEN"]}))
        if json.loads(await ws.recv()).get("type") != "auth_ok":
            raise SystemExit("HA auth failed")
        n = 0

        async def call(t):
            nonlocal n
            n += 1
            await ws.send(json.dumps({"id": n, "type": t}))
            while True:
                m = json.loads(await ws.recv())
                if m.get("id") == n:
                    return m["result"]

        ents = await call("config/entity_registry/list")
        devs = await call("config/device_registry/list")
        states = await call("get_states")
    return ents, devs, {s["entity_id"]: s["state"] for s in states}


def ignored(name):
    """Substring match against .ha_offline_ignore. A line may end with
    ` ;; YYYY-MM-DD`, after which that pattern stops applying."""
    try:
        lines = [l.strip() for l in open(IGNORE_FILE) if l.strip() and not l.startswith("#")]
    except OSError:
        lines = DEFAULT_IGNORE
    today = time.strftime("%Y-%m-%d")
    for line in lines:
        pat, _, until = (part.strip() for part in line.partition(";;"))
        if until and today >= until:
            continue
        if pat.lower() in name.lower():
            return True
    return False


def offline_now():
    ents, devs, states = asyncio.run(fetch())
    dev_names = {d["id"]: d.get("name_by_user") or d.get("name") or d["id"] for d in devs if not d.get("disabled_by")}
    groups = {}
    for e in ents:
        if e.get("disabled_by") or e.get("hidden_by"):
            continue
        eid = e["entity_id"]
        if eid.split(".")[0] in SKIP_DOMAINS or eid not in states:
            continue
        key = e.get("device_id") or eid
        if e.get("device_id") and e["device_id"] not in dev_names:
            continue
        groups.setdefault(key, []).append(states[eid])
    out = {}
    for key, sts in groups.items():
        if sts and all(s == "unavailable" for s in sts):
            name = dev_names.get(key, key)
            if not ignored(name):
                out[key] = name
    return out


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    now = offline_now()
    if mode == "--list":
        for name in sorted(now.values(), key=str.lower):
            print(name)
        return
    try:
        prev = json.load(open(STATE_FILE))
    except (OSError, ValueError):
        prev = None
    if prev is None:
        # First run: record the baseline silently so existing outages don't flood.
        json.dump({"offline": now, "pending": {}, "ts": time.time()}, open(STATE_FILE, "w"))
        return
    old = prev.get("offline", {})
    pending = prev.get("pending", {})
    # Alert only once a device has been offline on two consecutive checks, so a
    # reboot or brief Wi-Fi blip stays silent.
    new = {k: v for k, v in now.items() if k not in old and k in pending}
    still_pending = {k: v for k, v in now.items() if k not in old and k not in pending}
    back = {k: v for k, v in old.items() if k not in now}
    reported = {k: v for k, v in now.items() if k in old or k in new}
    for name in sorted(new.values(), key=str.lower):
        print(f"OFFLINE: {name}")
    for name in sorted(back.values(), key=str.lower):
        print(f"BACK ONLINE: {name}")
    if mode != "--peek":
        json.dump({"offline": reported, "pending": still_pending, "ts": time.time()}, open(STATE_FILE, "w"))


if __name__ == "__main__":
    main()
