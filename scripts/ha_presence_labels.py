#!/usr/bin/env python3
"""Create presence lighting labels in HA and attach them to automations.

Usage: ha_presence_labels.py [entity_id ...]
With no args, labels the default 5 motion lighting automations.
Hallway also gets presence_keep_on (never disabled by the toggle).
Existing labels on each entity are preserved.
"""
import asyncio, json, os, sys
import websockets

URL = "ws://ha:8123/api/websocket"
DEFAULT = [
    "automation.motion_lighting_dining",
    "automation.motion_lighting_kitchen",
    "automation.motion_lighting_hallway",
    "automation.motion_lighting_office",
    "automation.motion_lighting_kitchen_dining_off",
]
KEEP_ON = {"automation.motion_lighting_hallway"}
LABELS = {
    "presence_lighting": ("Presence lighting", "mdi:motion-sensor", "Motion/presence lighting automations controlled by script.presence_lighting_set"),
    "presence_keep_on": ("Presence keep on", "mdi:lock-check", "Presence lighting automations the toggle never turns off"),
}


async def main(entities):
    async with websockets.connect(URL, max_size=None) as ws:
        await ws.recv()
        await ws.send(json.dumps({"type": "auth", "access_token": os.environ["HA_TOKEN"]}))
        if json.loads(await ws.recv())["type"] != "auth_ok":
            sys.exit("auth failed")
        n = 0

        async def call(**msg):
            nonlocal n
            n += 1
            msg["id"] = n
            await ws.send(json.dumps(msg))
            while True:
                r = json.loads(await ws.recv())
                if r.get("id") == n:
                    if not r.get("success"):
                        raise RuntimeError(f"{msg['type']}: {r.get('error')}")
                    return r.get("result")

        existing = {l["label_id"]: l for l in await call(type="config/label_registry/list")}
        name_to_id = {l["name"].lower(): l["label_id"] for l in existing.values()}
        ids = {}
        for key, (name, icon, desc) in LABELS.items():
            lid = key if key in existing else name_to_id.get(name.lower())
            if not lid:
                res = await call(type="config/label_registry/create", name=name, icon=icon, description=desc)
                lid = res["label_id"]
                print(f"created label {lid}")
            ids[key] = lid
        for eid in entities:
            ent = await call(type="config/entity_registry/get", entity_id=eid)
            labels = set(ent.get("labels") or [])
            want = labels | {ids["presence_lighting"]}
            if eid in KEEP_ON:
                want.add(ids["presence_keep_on"])
            if want != labels:
                await call(type="config/entity_registry/update", entity_id=eid, labels=sorted(want))
                print(f"labelled {eid}: {sorted(want)}")
            else:
                print(f"ok {eid}")
        print("label ids:", ids)


asyncio.run(main(sys.argv[1:] or DEFAULT))
