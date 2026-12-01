#!/bin/bash
# Weekly tool/repo update check (Sunday 6pm ET, OpenClaw command job, no model).
# Auto-updates everything with a test/backup + rollback (Sami, Nov 22 2026); OpenClaw stays report-only per UPDATE_POLICY.md.
# Ends with a "Your action" list (reboot, sign-in expiry, failures).
# Sends one Telegram summary.
export PATH="$HOME/.local/bin:$PATH"
BOT_TOKEN=$(grep TELEGRAM_BOT_TOKEN ~/.openclaw/.env | cut -d= -f2)
CHAT_ID="<TELEGRAM_CHAT_ID>"
OUT=""
add(){ OUT+="$1"$'\n'; }

# 1. Playwright (auto-update, test launch, roll back on failure)
cd ~/playwright || exit 1
OLD=$(npx playwright --version 2>/dev/null | awk '{print $2}')
NEW=$(npm view playwright version 2>/dev/null)
if [ -n "$NEW" ] && [ "$NEW" != "$OLD" ]; then
  cp package.json /tmp/pw_package.json.bak; cp package-lock.json /tmp/pw_lock.bak 2>/dev/null
  if npm install playwright@latest >/tmp/wtu_pw.log 2>&1 && npx playwright install chromium >>/tmp/wtu_pw.log 2>&1 \
     && env -u HTTP_PROXY -u HTTPS_PROXY -u http_proxy -u https_proxy -u ALL_PROXY node -e "const {chromium}=require('playwright');(async()=>{const b=await chromium.launch();const p=await b.newPage();await p.goto('https://www.google.com');await b.close()})().catch(e=>{console.error('LAUNCH TEST',e.message);process.exit(1)})" 2>>/tmp/wtu_pw.log; then
    add "✅ Playwright $OLD → $NEW (launch test passed)"
  else
    cp /tmp/pw_package.json.bak package.json; cp /tmp/pw_lock.bak package-lock.json 2>/dev/null; npm ci >/dev/null 2>&1
    add "❌ Playwright $NEW update failed the launch test, rolled back to $OLD (log /tmp/wtu_pw.log)"
  fi
else add "Playwright $OLD is current"; fi

# 2. uv tools (SkillSpector, manim, piper)
UV=$(uv tool upgrade --all 2>&1 | grep -E "^ [+-] " | grep -E "skillspector|manim|piper" | head -5)
[ -n "$UV" ] && add "✅ uv tools updated: $(echo "$UV" | tr '\n' ';' | cut -c1-200)" || add "uv tools are current"

ACT=""
act(){ ACT+="• $1"$'\n'; }

# 3. OpenClaw (report only: UPDATE_POLICY.md section 11 forbids unattended updates; held until a stable release has 50cfa7d2eb84)
OC=$(openclaw update status 2>&1 | grep -E "^│ Update" | sed 's/│//g;s/  */ /g')
CUR=$(openclaw --version 2>/dev/null | head -1)
add "OpenClaw: $CUR |$OC (held by policy until a stable release has the fix; openclaw-fix-watch will tell you)"

# 4. Qdrant (auto: snapshot every collection, upgrade, verify point counts, roll back on mismatch)
QDIR=~/mem0-stack; SNAP=~/openclaw-archive/qdrant-snapshots; mkdir -p "$SNAP"
QKEY=$(grep '^QDRANT_API_KEY=' $QDIR/.env | cut -d= -f2-)
qcols(){ curl -s -H "api-key: $QKEY" localhost:6333/collections | python3 -c "import sys,json;print(' '.join(x['name'] for x in json.load(sys.stdin)['result']['collections']))"; }
qpts(){ for c in $(qcols); do curl -s -H "api-key: $QKEY" "localhost:6333/collections/$c" | python3 -c "import sys,json;print('$c',json.load(sys.stdin)['result']['points_count'])"; done; }
RUN=$(curl -s localhost:6333/ | python3 -c "import sys,json;print(json.load(sys.stdin)['version'])" 2>/dev/null)
LATEST=$(curl -s https://api.github.com/repos/qdrant/qdrant/releases/latest | python3 -c "import sys,json;print(json.load(sys.stdin)['tag_name'].lstrip('v'))" 2>/dev/null)
if [ -n "$LATEST" ] && [ -n "$RUN" ] && [ "$RUN" != "$LATEST" ]; then
  OK=1
  for c in $(qcols); do
    S=$(curl -s -X POST -H "api-key: $QKEY" "localhost:6333/collections/$c/snapshots?wait=true" | python3 -c "import sys,json;print(json.load(sys.stdin)['result']['name'])" 2>/dev/null)
    [ -n "$S" ] && curl -sf -H "api-key: $QKEY" "localhost:6333/collections/$c/snapshots/$S" -o "$SNAP/$S" || OK=0
  done
  find "$SNAP" -type f -mtime +30 -delete
  if [ $OK = 1 ]; then
    BEFORE=$(qpts); cd $QDIR; cp docker-compose.yml docker-compose.yml.bak-v$RUN
    sed -i "s#qdrant/qdrant:v$RUN#qdrant/qdrant:v$LATEST#" docker-compose.yml
    env -u QDRANT_API_KEY docker compose pull qdrant >/tmp/wtu_qd.log 2>&1 && env -u QDRANT_API_KEY docker compose up -d qdrant >>/tmp/wtu_qd.log 2>&1
    for i in $(seq 1 20); do sleep 3; NOWV=$(curl -s localhost:6333/ | python3 -c "import sys,json;print(json.load(sys.stdin)['version'])" 2>/dev/null) && [ -n "$NOWV" ] && break; done
    sleep 5; AFTER=$(qpts)
    if [ "$NOWV" = "$LATEST" ] && [ "$BEFORE" = "$AFTER" ]; then add "✅ Qdrant $RUN → $LATEST (snapshot taken, point counts match)"
    else cp docker-compose.yml.bak-v$RUN docker-compose.yml; env -u QDRANT_API_KEY docker compose up -d qdrant >>/tmp/wtu_qd.log 2>&1
      add "❌ Qdrant $LATEST failed verification, rolled back to $RUN (log /tmp/wtu_qd.log)"; act "Qdrant upgrade failed and was rolled back. Ask HomeMaster to look at /tmp/wtu_qd.log."; fi
    cd ~
  else add "❌ Qdrant snapshot failed, upgrade to $LATEST skipped"; act "Qdrant snapshot failed. Ask HomeMaster to check it."; fi
else add "Qdrant $RUN is current"; fi

# 5. Claude Code CLI (auto: claude update, then a one-word smoke test)
CC=$(claude --version 2>/dev/null | awk '{print $1}'); CCL=$(npm view @anthropic-ai/claude-code version 2>/dev/null)
if [ -n "$CCL" ] && [ "$CC" != "$CCL" ]; then
  timeout 300 claude update >/tmp/wtu_cc.log 2>&1; CCN=$(claude --version 2>/dev/null | awk '{print $1}')
  T=$(env -u TELEGRAM_BOT_TOKEN -u ANTHROPIC_API_KEY timeout 90 claude -p "reply with the word ok" --model claude-haiku-5-5 --settings '{"enabledPlugins":{"telegram@claude-plugins-official":false}}' 2>&1)
  if echo "$T" | grep -qi "^ok"; then add "✅ Claude Code $CC → $CCN (smoke test passed)"
  else add "❌ Claude Code $CC → $CCN, smoke test failed"; act "Claude Code smoke test failed after the update. Ask HomeMaster to check it, because every model call goes through it."; fi
  echo "$T" | grep -qi "sign-in ends" && act "Claude sign-in: $(echo "$T" | grep -i 'sign-in ends' | cut -c1-160) Run: claude auth login"
else add "Claude Code $CC is current"; fi

# 6. apt (auto: passwordless sudo apt-get upgrade, keeps existing config files)
APT=$(apt list --upgradable 2>/dev/null | grep -c upgradable)
if [ "$APT" -gt 0 ]; then
  if sudo -n /usr/bin/apt-get upgrade -y -o Dpkg::Options::=--force-confold >/tmp/wtu_apt.log 2>&1; then
    LEFT=$(apt list --upgradable 2>/dev/null | grep -c upgradable)
    add "✅ apt: upgraded $APT packages ($LEFT held back)"
    [ "$LEFT" -gt 0 ] && act "apt: $LEFT packages held back (need dist-upgrade). Ask HomeMaster to review them."
  else add "❌ apt upgrade failed (log /tmp/wtu_apt.log)"; act "apt upgrade failed. Ask HomeMaster to look at /tmp/wtu_apt.log."; fi
else add "apt is current"; fi
[ -f /var/run/reboot-required ] && act "Reboot needed (kernel/system update). Pick a quiet window and tell HomeMaster \"reboot the Beelink\"; HA, mem0 and the gateway come back on their own."

[ -n "$ACT" ] && OUT+=$'\n'"Your action:"$'\n'"$ACT" || OUT+=$'\n'"Nothing needs your action."
MSG="Weekly tool update check"$'\n'"$OUT"
python3 - "$BOT_TOKEN" "$CHAT_ID" "$MSG" <<'PY'
import sys,json,urllib.request
t,c,m=sys.argv[1:4]
r=urllib.request.Request(f"https://api.telegram.org/bot{t}/sendMessage",json.dumps({"chat_id":c,"text":m}).encode(),{"Content-Type":"application/json"})
urllib.request.urlopen(r,timeout=20)
PY
