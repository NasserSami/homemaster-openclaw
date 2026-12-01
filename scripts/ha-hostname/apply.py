#!/usr/bin/env python3
"""Switch every live HA reference on the Beelink from the IP to the `ha` hostname.
Run only after install.sh has put `ha` into /etc/hosts. Backs up to /tmp/ha-hostname-backup."""
import os, re, shutil, socket, sys

H = os.path.expanduser("~")
W = f"{H}/.openclaw/workspace"
IP = "192.168.1.x"
if socket.gethostbyname("ha") != IP:
    sys.exit("ha does not resolve to %s yet; run install.sh first" % IP)

BK = "/tmp/ha-hostname-backup"
def edit(path, pairs):
    s = open(path).read(); o = s
    for a, b in pairs:
        s = s.replace(a, b)
    if s != o:
        dst = BK + path; os.makedirs(os.path.dirname(dst), exist_ok=True); shutil.copy2(path, dst)
        open(path, "w").write(s); print("edited", path)
    else:
        print("no change", path)

URL = [(f"http://{IP}:8123", "http://ha:8123"), (f"ws://{IP}:8123", "ws://ha:8123")]

# Scripts and services that run on the Beelink
for p in [f"{H}/haos-watchdog.sh", f"{H}/security-audit.sh", f"{H}/claude-code-home/heartbeat.sh",
          f"{H}/playwright/airbnb_calendar_monitor.py",
          f"{W}/esp32-voice/voice_server.py", f"{W}/ev-calc/server.py", f"{W}/tv-dashboard/server.py",
          f"{W}/bookings-dashboard/collect.py", f"{W}/scripts/car_log.py", f"{W}/scripts/ha_offline_check.py",
          f"{W}/scripts/marketplace_scan/marketplace_scan.py", f"{W}/.claude/settings.json"]:
    edit(p, URL)
edit(f"{H}/playwright/booking_automation.js", [(f"hostname: '{IP}'", "hostname: 'ha'")])
edit(f"{H}/security_monitor.sh", [(f"/dev/tcp/{IP}/8123", "/dev/tcp/ha/8123"),
                                   (f"Home Assistant DOWN ({IP}:8123)", "Home Assistant DOWN (ha:8123)")])

# Env files (HA_URL only; never printed)
for p in [f"{H}/.openclaw/.env", f"{H}/.config/openclaw/gateway.env"]:
    edit(p, [(f"HA_URL=http://{IP}:8123", "HA_URL=http://ha:8123"), (f'HA_URL="http://{IP}:8123"', 'HA_URL="http://ha:8123"')])

# Dashboard HA links stay as IPs (phones cannot resolve `ha`); ha-ip-changed rewrites them on a move

# Docs, skills, memory notes
DOC = URL + [(f"smart home at {IP}:8123", "smart home at http://ha:8123 (the `ha` hostname; IP lives only in /etc/hosts)"),
             (f"at {IP}:8123", "at http://ha:8123"), (f"KVM guest at {IP}", "KVM guest, hostname `ha`")]
for p in [f"{W}/SOUL.md", f"{W}/AGENTS.md", f"{W}/DEPLOYMENT.md", f"{W}/HANDOVER.md", f"{W}/OPENCLAW_SETUP.md",
          f"{W}/scripts/RESTORE.md", f"{W}/skills/cast-news/SKILL.md", f"{W}/scripts/kia_uvo_switch_prompt.md",
          f"{H}/.openclaw/agents/main/agent/workshop-skills/presence-automations-toggle/SKILL.md",
          f"{H}/claude-code-home/CLAUDE.md"]:
    if os.path.exists(p):
        edit(p, DOC)
