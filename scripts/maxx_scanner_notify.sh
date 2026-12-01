#!/usr/bin/env bash
# Zero-token wrapper for maxx_scanner.sh (which sends its own Telegram alerts
# for new lots). Prints NO_REPLY on a clean run so announce delivery stays
# silent, and a short failure summary otherwise. Replaces the Haiku wrapper (2026-10-28).
set -uo pipefail
SCRIPT=/home/user/.openclaw/workspace/scripts/maxx_scanner.sh
LOG=/tmp/maxx_scanner.log
start_lines=$( { wc -l < "$LOG"; } 2>/dev/null || echo 0)
timeout 840 bash "$SCRIPT" >/tmp/maxx_scanner_notify.out 2>&1; rc=$?
tail_new=$(tail -n +"$((start_lines+1))" "$LOG" 2>/dev/null)
bad=$(printf '%s\n' "$tail_new" | grep -E 'SCAN FAILED|PARTIAL FAILURE|TELEGRAM SEND FAILED' | tail -n 3)
if (( rc != 0 )) || [[ -n "$bad" ]]; then
  echo "Maxx scanner problem (rc=$rc):"
  [[ -n "$bad" ]] && printf '%s\n' "$bad"
  tail -n 4 /tmp/maxx_scanner_notify.out
  exit 0
fi
echo "NO_REPLY"
