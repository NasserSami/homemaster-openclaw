#!/usr/bin/env bash
# OpenClaw stable release watcher (command cron job, notify-only).
# Daily: fetch the latest stable tag from GitHub. Only when it is NEW, run
#   openclaw update --channel stable --dry-run
# to learn whether the stable release is compatible with this machine's
# database schema, then report to Telegram. Never performs an update.
# Prints NO_REPLY (suppressed by the scheduler) when there is nothing to say.
# Context: UPDATE_POLICY.md in the workspace root.
set -uo pipefail

OPENCLAW=/home/user/.local/bin/openclaw
DIR=/home/user/.openclaw/workspace/scripts
STATE="$DIR/openclaw_stable_release_seen.txt"
LOG="$DIR/openclaw_stable_release_watch.log"
log() { echo "[$(date '+%F %T')] $*" >> "$LOG"; }

latest=$(curl -s --max-time 20 https://api.github.com/repos/openclaw/openclaw/releases/latest \
  | python3 -c 'import sys,json; o=json.load(sys.stdin); print(o.get("tag_name","") if not o.get("prerelease") else "")' 2>/dev/null)
if [[ -z "$latest" ]]; then
  log "GitHub fetch failed or returned no stable tag; will retry tomorrow"
  echo "NO_REPLY"; exit 0
fi

last=$(cat "$STATE" 2>/dev/null || true)
if [[ "$latest" == "$last" && -z "${FORCE:-}" ]]; then
  log "no change ($latest)"
  echo "NO_REPLY"; exit 0
fi

running=$("$OPENCLAW" --version 2>/dev/null | head -1)
channel=$("$OPENCLAW" config get update.channel 2>/dev/null | grep -v -i warning | tr -d ' "\n')
[[ -z "$channel" ]] && channel=$("$OPENCLAW" config get update 2>/dev/null | python3 -c 'import sys,json; print(json.load(sys.stdin).get("channel",""))' 2>/dev/null)
channel=${channel:-unknown}
dry=$(timeout 300 "$OPENCLAW" update --channel stable --dry-run --json --yes 2>/dev/null | grep -v 'sessions.json')
verdict=$(printf '%s' "$dry" | python3 -c '
import sys, json, re
try:
    o = json.load(sys.stdin)
except Exception:
    print("UNKNOWN|the dry-run produced no parseable result (another update or doctor run may hold the lock)"); sys.exit()
refused = [n for n in o.get("notes", []) if n.startswith("Would refuse update")]
if refused:
    m = re.search(r"has schema (\d+); target supports (\d+)", refused[0])
    print("INCOMPATIBLE|" + (f"databases are at schema {m.group(1)}, the stable target only supports {m.group(2)}" if m else refused[0][:200]))
else:
    tv = o.get("run", {}).get("target", {}).get("version")
    print("COMPATIBLE|the dry-run reported no refusal (target version " + str(tv) + ")")
')
status=${verdict%%|*}; detail=${verdict#*|}
log "new tag $latest (last: ${last:-NONE}) -> $status: $detail"

case "$status" in
  INCOMPATIBLE)
    echo "$latest" > "$STATE"
    echo "🔔 New stable OpenClaw release: $latest. Gateway is running $running on the $channel channel.
Compatibility dry-run: NOT compatible ($detail). Do not update. See UPDATE_POLICY.md. Nothing was changed by this check." ;;
  COMPATIBLE)
    echo "$latest" > "$STATE"
    if [[ "$channel" == "stable" ]]; then
      cmd="openclaw backup create && OPENCLAW_TSDOWN_MAX_OLD_SPACE_MB=4608 openclaw update --yes"
      note="You are already on stable, so no channel change is needed."
    else
      cmd="openclaw backup create && OPENCLAW_TSDOWN_MAX_OLD_SPACE_MB=4608 openclaw update --channel stable --yes"
      note="Afterwards update UPDATE_POLICY.md to record the channel change."
    fi
    echo "🔔 New stable OpenClaw release: $latest. Gateway is running $running on the $channel channel.
Compatibility dry-run: compatible ($detail). To update:
$cmd
$note Nothing was changed by this check." ;;
  *)
    echo "🔔 New stable OpenClaw release: $latest. Gateway is running $running on the $channel channel.
Compatibility could not be evaluated: $detail. Run 'openclaw update --channel stable --dry-run' by hand before switching. This check will retry tomorrow." ;;
esac
