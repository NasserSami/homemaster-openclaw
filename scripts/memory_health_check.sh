#!/usr/bin/env bash
# Zero-token replacement for the nightly auto-memory health check (2026-10-28).
# 1) probe memory search; 2) if broken, force a reindex and re-probe;
# 3) if still broken, restart the gateway (stale cached state seen before).
# Prints NO_REPLY when the first probe succeeds.
set -uo pipefail
export PATH=/home/user/.local/bin:/usr/local/bin:/usr/bin:/bin
probe() { timeout 120 openclaw memory search --agent main --json --max-results 1 "health check test" 2>&1; }
# Parse the JSON instead of grepping: result snippets can contain words like "error".
ok() { printf '%s' "$1" | python3 -c '
import sys, json
try:
    d = json.load(sys.stdin)
except Exception:
    sys.exit(1)
if not isinstance(d, dict) or d.get("disabled") is True or d.get("error"):
    sys.exit(1)
sys.exit(0 if any(isinstance(d.get(k), list) for k in ("results", "hits", "matches")) else 1)
'; }
out=$(probe)
if ok "$out"; then echo "NO_REPLY"; exit 0; fi
timeout 900 openclaw memory index --force --agent main >/tmp/memory_health_reindex.log 2>&1
out2=$(probe)
if ok "$out2"; then echo "Memory search was unhealthy; a forced reindex fixed it."; exit 0; fi
echo "Memory search still unhealthy after reindex; restarting the gateway to clear stale state. Next run will confirm."
printf '%s\n' "$out2" | head -c 300; echo
nohup /home/user/.openclaw/restart-gateway.sh >/tmp/memory_health_restart.log 2>&1 &
exit 0
