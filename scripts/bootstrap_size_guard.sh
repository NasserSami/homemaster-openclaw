#!/usr/bin/env bash
# Bootstrap size guard: keeps injected workspace files under OpenClaw's truncation caps.
# Zero tokens when everything fits (prints NO_REPLY). When a file crosses its trigger,
# backs it up, runs a Sonnet `claude -p` pass that MOVES sections (verbatim) into
# on-demand reference files with MUST-read pointers, verifies, commits and reports.
set -uo pipefail
WS="${GUARD_WS:-$HOME/.openclaw/workspace}"
ARCHIVE="${GUARD_ARCHIVE:-$HOME/openclaw-archive}"
cd "$WS" || { echo "bootstrap guard: workspace missing"; exit 0; }

PER_FILE_CAP=20000; PER_FILE_TRIGGER=19000; PER_FILE_TARGET=16000
USER_CAP=4000;      USER_TRIGGER=3800;      USER_TARGET=3200
TOTAL_CAP=60000

FILES=(AGENTS.md SOUL.md IDENTITY.md USER.md MEMORY.md TOOLS.md HEARTBEAT.md)
size() { [ -f "$1" ] && wc -c <"$1" | tr -d ' ' || echo 0; }

over=(); total=0
for f in "${FILES[@]}"; do
  s=$(size "$f"); total=$((total + s))
  if [ "$f" = USER.md ]; then trig=$USER_TRIGGER; else trig=$PER_FILE_TRIGGER; fi
  [ "$s" -gt "$trig" ] && over+=("$f")
done

if [ "${#over[@]}" -eq 0 ] && [ "$total" -le $((TOTAL_CAP - 2000)) ]; then
  echo NO_REPLY; exit 0
fi
if [ "${#over[@]}" -eq 0 ]; then
  echo "⚠️ Bootstrap guard: total injected size is ${total}/${TOTAL_CAP} chars (no single file over its trigger). Needs a manual look."
  exit 0
fi

stamp=$(date +%Y-%m-%d-%H%M)
mkdir -p "$ARCHIVE"
report=()
for f in "${over[@]}"; do
  before=$(size "$f")
  cp -p "$f" "$ARCHIVE/$f.pre-guard-$stamp"
  if [ "$f" = USER.md ]; then cap=$USER_CAP; target=$USER_TARGET
    dest_rule="Move overflow detail (not directives) from USER.md into MEMORY.md under a suitable heading, keeping USER.md to short profile directives."
  else cap=$PER_FILE_CAP; target=$PER_FILE_TARGET
    dest_rule="Move whole low-frequency sections or rule groups into on-demand reference files. Prefer existing ones (HOME_ASSISTANT.md, OPENCLAW_SETUP.md, UPDATE_POLICY.md, HOME_SETUP.md, DEPLOYMENT.md); create a new UPPER_CASE.md file only if nothing fits. In $f, replace each moved block with ONE line pointing to the file with 'MUST read before <trigger situation>', and list any new file under '## On-Demand Reference Files'."
  fi
  prompt="You are trimming $WS/$f, an OpenClaw bootstrap file injected into every session. It is $before chars; the truncation cap is $cap. Bring it to at most $target chars.
Rules:
- Never delete or reword a rule or fact. Only MOVE text verbatim. $dest_rule
- Keep in $f everything needed on most turns: identity, red lines, secrets/env rules, task-completion rules, memory rules, usage-efficiency rules, messaging rules.
- Keep the file's existing structure and voice. Do not touch any other bootstrap file except as a destination stated above.
- When done, run: wc -c $f and print one final line: MOVED: <short list of what moved where>."
  out=$(cd "$WS" && env -u ANTHROPIC_API_KEY -u TELEGRAM_BOT_TOKEN timeout 900 claude -p "$prompt" \
        --model claude-sonnet-5-5 \
        --settings '{"enabledPlugins":{"telegram@claude-plugins-official":false}}' \
        --permission-mode acceptEdits \
        --allowedTools "Read,Write,Edit,Glob,Grep,Bash(wc:*)" 2>&1)
  after=$(size "$f")
  moved=$(printf '%s\n' "$out" | grep -E '^MOVED:' | tail -1)
  if [ "$after" -ge "$before" ] || [ "$after" -gt "$cap" ] || [ "$after" -lt 2000 ]; then
    cp -p "$ARCHIVE/$f.pre-guard-$stamp" "$f"
    report+=("❌ $f: auto-trim failed (${before} → ${after} chars), restored from backup. Needs a manual trim.")
  else
    git add -- ./*.md >/dev/null 2>&1
    git commit -q -m "bootstrap guard: trim $f ${before} -> ${after} chars" >/dev/null 2>&1
    report+=("✂️ $f trimmed ${before} → ${after} chars (cap ${cap}). ${moved:-MOVED: see git log}. Backup: $ARCHIVE/$f.pre-guard-$stamp")
  fi
done
echo "Bootstrap size guard"
printf '%s\n' "${report[@]}"
