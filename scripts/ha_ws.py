#!/usr/bin/env python3
"""Send one or more HA websocket commands. Usage: ha_ws.py '<json cmd>' ['<json cmd>' ...]
Each arg is a JSON object without "id". Prints each result (truncated)."""
import asyncio, json, os, sys
import websockets

HA_WS = "ws://ha:8123/api/websocket"

async def main(cmds):
    async with websockets.connect(HA_WS, max_size=None, proxy=None, open_timeout=20) as ws:
        await ws.recv()
        await ws.send(json.dumps({"type": "auth", "access_token": os.environ["HA_TOKEN"]}))
        if json.loads(await ws.recv()).get("type") != "auth_ok":
            raise SystemExit("auth failed")
        for i, c in enumerate(cmds, 1):
            msg = json.loads(c); msg["id"] = i
            await ws.send(json.dumps(msg))
            while True:
                r = json.loads(await asyncio.wait_for(ws.recv(), 300))
                if r.get("id") == i and r.get("type") == "result":
                    break
            out = json.dumps(r)
            print(out[:int(os.environ.get("MAXOUT", "3000"))])

asyncio.run(main(sys.argv[1:]))
