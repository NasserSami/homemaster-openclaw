#!/usr/bin/env bash
# HomeMaster backup → Google Drive via rclone
# Run by: systemd timer (user-backup.timer)
# Setup: see /home/user/.openclaw/workspace/scripts/backup-README.md

set -euo pipefail

REMOTE="gdrive:HomeMaster-Backup"
LOG="/home/user/.openclaw/workspace/scripts/backup.log"
STAGE="/tmp/user-backup-$$"
DATE=$(date +%Y-%m-%d)

WARNINGS=()

log() { echo "[$(date -Iseconds)] $*" | tee -a "$LOG"; }
warn() { log "WARN: $*"; WARNINGS+=("$*"); }

# Telegram alert on failure. Token comes from .env — never inline it here.
tg_alert() {
    local token
    token=$(grep '^TELEGRAM_BOT_TOKEN=' /home/user/.openclaw/.env | cut -d= -f2-)
    [ -n "$token" ] || return 0
    curl -s -o /dev/null --max-time 20 -X POST "https://api.telegram.org/bot${token}/sendMessage" \
        -d "chat_id=<TELEGRAM_CHAT_ID>" --data-urlencode "text=$1" || true
}

on_error() {
    local line=$1
    log "FATAL: backup aborted at line $line"
    tg_alert "❌ Nightly backup FAILED at line $line ($(date '+%Y-%m-%d %H:%M')). Check ~/.openclaw/workspace/scripts/backup.log on the Beelink."
}
trap 'on_error $LINENO' ERR

cleanup() { rm -rf "$STAGE"; }
trap cleanup EXIT

mkdir -p "$STAGE"
log "=== Backup start: $DATE ==="

# 1. OpenClaw config + workspace (skip caches, node_modules, logs)
# The gateway keeps its live SQLite DBs open in WAL mode, so tar'ing them reads a
# half-written file ("file changed as we read it"). Exclude the live DBs + WAL/SHM
# from the tar and take consistent copies with the SQLite online backup API instead.
log "Archiving OpenClaw..."
tar --anchored \
    --exclude='.openclaw/state/openclaw.sqlite' \
    --exclude='.openclaw/state/openclaw-quarantine.sqlite' \
    --exclude='.openclaw/state/*-wal' --exclude='.openclaw/state/*-shm' \
    --exclude='.openclaw/agents/*/agent/openclaw-agent.sqlite' \
    --exclude='.openclaw/agents/*/agent/*-wal' --exclude='.openclaw/agents/*/agent/*-shm' \
    --exclude='.openclaw/agents/*/agent/*.memory-reindex-*' \
    --exclude='.openclaw/backups' --exclude='.openclaw/state/*.bak' --exclude='.openclaw/agents/*/agent/*.bak' \
    --exclude='.openclaw/memory/*.migrated' --exclude='.openclaw/memory/*.tmp-*' --exclude='.openclaw/tmp' \
    --no-anchored --exclude='node_modules' --exclude='.cache' --exclude='*.log' --exclude='venv' \
    -czf "$STAGE/openclaw-${DATE}.tar.gz" \
    -C /home/user .openclaw 2>>"$LOG" || warn "openclaw tar had errors"

log "Snapshotting OpenClaw SQLite DBs..."
mkdir -p "$STAGE/sqlite"
python3 -I - "$STAGE/sqlite" >>"$LOG" 2>&1 <<'PY' || warn "openclaw sqlite snapshot failed"
import glob, os, sqlite3, sys
home, out = "/home/user", sys.argv[1]
dbs = [".openclaw/state/openclaw.sqlite", ".openclaw/state/openclaw-quarantine.sqlite"]
dbs += sorted(os.path.relpath(p, home) for p in glob.glob(f"{home}/.openclaw/agents/*/agent/openclaw-agent.sqlite"))
for rel in dbs:
    src_path = os.path.join(home, rel)
    if not os.path.exists(src_path):
        continue
    dst_path = os.path.join(out, rel)
    os.makedirs(os.path.dirname(dst_path), exist_ok=True)
    src = sqlite3.connect(f"file:{src_path}?mode=ro", uri=True, timeout=60)
    dst = sqlite3.connect(dst_path)
    src.backup(dst)
    ok = dst.execute("PRAGMA quick_check").fetchone()[0]
    dst.close(); src.close()
    if ok != "ok":
        raise SystemExit(f"quick_check failed for {rel}: {ok}")
    print(f"sqlite snapshot ok: {rel}")
PY
tar -czf "$STAGE/openclaw-sqlite-${DATE}.tar.gz" -C "$STAGE/sqlite" .openclaw 2>>"$LOG" || warn "openclaw sqlite tar failed"
rm -rf "$STAGE/sqlite"

# 2. mem0 / Qdrant snapshot (via Qdrant snapshot API; requires api-key since May 2026)
log "Snapshotting Qdrant (full)..."
QDRANT_API_KEY=$(grep '^QDRANT_API_KEY=' /home/user/.openclaw/.env | cut -d= -f2-)
curl -fsS -X POST -H "api-key: ${QDRANT_API_KEY}" 'http://127.0.0.1:6333/snapshots?wait=true' >>"$LOG" 2>&1 || warn "qdrant snapshot failed"

# 2b. mem0 history DB + config (~/.mem0)
log "Archiving ~/.mem0..."
tar -czf "$STAGE/mem0-data-${DATE}.tar.gz" -C /home/user .mem0 2>>"$LOG" || warn "mem0 data tar partial"
# Keep only the newest full snapshot in container (prevents accumulation)
docker exec qdrant sh -c 'cd /qdrant/snapshots && ls -t full-snapshot-*.snapshot 2>/dev/null | tail -n +2 | xargs -r rm -f; ls -t full-snapshot-*.snapshot.checksum 2>/dev/null | tail -n +2 | xargs -r rm -f' 2>>"$LOG" || true
# Copy snapshots out of container
docker cp qdrant:/qdrant/snapshots "$STAGE/qdrant-snapshots" 2>>"$LOG" || warn "qdrant snapshot copy failed"

# 3. User-readable system configs (no sudo)
log "Archiving user systemd + readable configs..."
CONFIG_FILES=()
for f in .config/systemd .config/rclone .bashrc .bash_profile .profile .bash_logout .ssh/authorized_keys .ssh/config; do
    [ -e "/home/user/$f" ] && CONFIG_FILES+=("$f")
done
tar -czf "$STAGE/configs-${DATE}.tar.gz" \
    -C /home/user "${CONFIG_FILES[@]}" \
    2>>"$LOG" || warn "configs tar partial"
# mem0-stack source (compose file + server.py) — small, worth keeping
tar --exclude='venv' --exclude='venv312' --exclude='__pycache__' --exclude='*.log' \
    -czf "$STAGE/mem0-stack-${DATE}.tar.gz" \
    -C /home/user mem0-stack 2>>"$LOG" || warn "mem0-stack tar partial"

# 4. Push to Drive
log "Uploading to $REMOTE..."
rclone copy "$STAGE" "$REMOTE/$DATE" --transfers 2 --retries 3 2>>"$LOG"

# 5. Retention: keep last 14 daily backups
log "Pruning old backups (keep 14d)..."
rclone delete "$REMOTE" --min-age 14d --rmdirs 2>>"$LOG" || true

# 6. Alert on partial failure (steps that warned instead of aborting)
if [ ${#WARNINGS[@]} -gt 0 ]; then
    tg_alert "⚠️ Nightly backup finished WITH WARNINGS ($(date '+%Y-%m-%d %H:%M')): $(printf '%s; ' "${WARNINGS[@]}")Check backup.log on the Beelink."
fi

log "=== Backup complete (warnings: ${#WARNINGS[@]}) ==="
