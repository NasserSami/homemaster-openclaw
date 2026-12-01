#!/usr/bin/env bash
# One-off fix (2026-09-16): remove a stale "all_private_chats" command menu on the
# Telegram bot. Telegram resolves menus as chat > all_private_chats > default, so a
# leftover 3-command private-chat menu (start/help/status) hid the 70-command default
# menu that OpenClaw registers. OpenClaw only manages the default and group scopes,
# so it never clears this one. Safe to re-run; only touches the private-chat scope.
set -euo pipefail
tok=""
for f in "$HOME/.openclaw/gateway.systemd.env" "$HOME/.openclaw/.env"; do
  [[ -f "$f" ]] || continue
  tok=$(sed -n -E 's/^[[:space:]]*(export[[:space:]]+)?TELEGRAM_BOT_TOKEN=["'"'"']?([^"'"'"'[:space:]]+).*/\2/p' "$f" | head -1)
  [[ -n "$tok" ]] && break
done
[[ -n "$tok" ]] || { echo "TELEGRAM_BOT_TOKEN not found in env files"; exit 1; }
api="https://api.telegram.org/bot${tok}"
scope='{"type":"all_private_chats"}'
tg() { # tg <method> [language_code]
  if [[ -n "${2:-}" ]]; then curl -s --max-time 20 -G "$api/$1" --data-urlencode "scope=$scope" --data-urlencode "language_code=$2";
  else curl -s --max-time 20 -G "$api/$1" --data-urlencode "scope=$scope"; fi
}
show() { tg getMyCommands "${1:-}" | python3 -c 'import sys,json; r=json.load(sys.stdin); print("   ", r.get("ok"), [c["command"] for c in r.get("result",[])])'; }
echo "before (all_private_chats):"; show; echo "before (all_private_chats, en):"; show en
for lang in "" en; do
  tg deleteMyCommands "$lang" | python3 -c 'import sys,json; r=json.load(sys.stdin); print("delete ->", r.get("ok"), r.get("description",""))'
done
echo "after (all_private_chats):"; show; echo "after (all_private_chats, en):"; show en
echo -n "default menu size: "; curl -s --max-time 20 "$api/getMyCommands" | python3 -c 'import sys,json; print(len(json.load(sys.stdin)["result"]))'
