#!/usr/bin/env bash
# Monthly safe disk clean. Usage: monthly_disk_clean.sh [--apply]  (default: dry run)
APPLY=0; [ "$1" = "--apply" ] && APPLY=1
H=/home/user
before=$(df --output=used -BG / | tail -1 | tr -dc 0-9)
# Skip only for a real `openclaw update` (not `update status`) or `openclaw doctor`.
# The old `pgrep -f 'openclaw.*(update|doctor)'` also matched the Sunday security
# audit's `openclaw update status` and any shell whose command line held the pattern.
busy=$(ps -eo pid=,args= | awk -v self=$$ -v parent=$PPID '
  $1 != self && $1 != parent {
    for (i = 2; i < NF; i++) {
      n = split($i, a, "/"); b = a[n]; gsub(/[;"'\'']/, "", b)
      if (b != "openclaw" && b != "openclaw.mjs") continue
      c = $(i+1); d = $(i+2); gsub(/[;"'\'']/, "", c); gsub(/[;"'\'']/, "", d)
      if (c == "doctor" || (c == "update" && d != "status")) { print; exit }
    }
  }')
if [ -n "$busy" ]; then echo "SKIPPED: an openclaw update/doctor is running: $busy"; exit 0; fi
del() { # path
  [ -e "$1" ] || return
  echo "$([ $APPLY = 1 ] && echo DELETE || echo WOULD-DELETE) $(du -xsh "$1" 2>/dev/null | cut -f1) $1"
  [ $APPLY = 1 ] && rm -rf "$1"
}
# 1. stale update leftovers (older than 3 days)
for p in $H/openclaw/node_modules.openclaw-update-*.tmp $H/openclaw-update-runtime-* $H/.openclaw.update-captures; do
  [ -e "$p" ] && [ -n "$(find "$p" -maxdepth 0 -mtime +3)" ] && del "$p"
done
# 2. openclaw backups older than 30 days, always keeping the 3 newest pre-update-* dirs
keep=$(ls -1dt $H/.openclaw/backups/pre-update-* 2>/dev/null | head -3)
for p in $(find $H/.openclaw/backups -mindepth 1 -maxdepth 1 -mtime +30); do
  echo "$keep" | grep -qxF "$p" || del "$p"
done
# 3. pnpm store (pure cache) if over 10G
s=$(du -xsm $H/.local/share/pnpm/store 2>/dev/null | cut -f1)
[ "${s:-0}" -gt 10240 ] && del $H/.local/share/pnpm/store
# 4. npm cache
n=$(du -xsh $H/.npm/_cacache 2>/dev/null | cut -f1)
[ -n "$n" ] && { echo "$([ $APPLY = 1 ] && echo CLEAN || echo WOULD-CLEAN) npm cache $n"; [ $APPLY = 1 ] && npm cache clean --force >/dev/null 2>&1; }
# report only (needs sudo / judgment)
echo "REPORT journal: $(journalctl --disk-usage 2>/dev/null | grep -o '[0-9.]*[GM]' | tail -1)"
echo "REPORT cache dirs: $(du -xsh $H/.cache 2>/dev/null | cut -f1) | /var/log: $(du -xsh /var/log 2>/dev/null | cut -f1)"
after=$(df --output=used -BG / | tail -1 | tr -dc 0-9)
echo "DISK: $(df -h / | tail -1 | awk '{print $3" used, "$4" free, "$5}') (freed ~$((before-after))G)"
