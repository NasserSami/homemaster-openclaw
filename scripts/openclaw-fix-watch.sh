#!/usr/bin/env bash
# OpenClaw blocking-fix watcher (command cron job, notify-only, weekly).
# Since 2026-11-15 we run 2026.11.3. Do not take the next update until a stable release contains:
#   A) updater fix PR #193134 (commit 50cfa7d2, issue #197083): post-install Doctor fails with
#      "Predecessor stop receipt publication could not be verified" when any connection opens
#      the state DB during a generation read; update ends state-migrated-no-rollback (hit on 11.3).
#   B) informational only: issue #182744 (Control UI "Session read batch cannot reenter ...").
# Reports to Telegram only when the status changes; prints NO_REPLY otherwise.
# Never performs an update. Context: UPDATE_POLICY.md in the workspace root.
set -uo pipefail

DIR=/home/user/.openclaw/workspace/scripts
STATE="$DIR/openclaw_fix_watch_state.txt"
LOG="$DIR/openclaw_fix_watch.log"
log() { echo "[$(date '+%F %T')] $*" >> "$LOG"; }

result=$(python3 -I - <<'PY'
import json, re, urllib.request

API = "https://api.github.com/repos/openclaw/openclaw"
INSTALLED = (2026, 11, 3)
FIX_A_COMMIT = "50cfa7d2eb8416492867d6b1d679c814357b932a"

def get(url, raw=False):
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json",
                                               "User-Agent": "openclaw-fix-watch"})
    with urllib.request.urlopen(req, timeout=20) as r:
        body = r.read().decode("utf-8", "replace")
    return body if raw else json.loads(body)

def ver(tag):
    m = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", tag or "")
    return tuple(map(int, m.groups())) if m else None

def tag_contains(tag, sha):
    try:
        return get(f"{API}/compare/{sha}...{tag}").get("status") in ("ahead", "identical")
    except Exception:
        return False

def changelog_mentions(tag, numbers):
    try:
        text = get(f"https://raw.githubusercontent.com/openclaw/openclaw/{tag}/CHANGELOG.md", raw=True)
    except Exception:
        return False
    return any(re.search(rf"#{n}\b", text) for n in numbers)

def fix_b_refs():
    """State of #182744 plus the commits and PR numbers that closed it, if any."""
    issue = get(f"{API}/issues/182744")
    shas, prs = set(), {182744}
    if issue.get("state") == "closed":
        for ev in get(f"{API}/issues/182744/timeline?per_page=100"):
            if ev.get("event") == "closed" and ev.get("commit_id"):
                shas.add(ev["commit_id"])
            src = (ev.get("source") or {}).get("issue") or {}
            if ev.get("event") == "cross-referenced" and src.get("pull_request", {}).get("merged_at"):
                prs.add(src["number"])
                try:
                    sha = get(f"{API}/pulls/{src['number']}").get("merge_commit_sha")
                    if sha:
                        shas.add(sha)
                except Exception:
                    pass
    return issue.get("state"), shas, prs

try:
    releases = [r for r in get(f"{API}/releases?per_page=30")
                if not r.get("prerelease") and not r.get("draft")
                and ver(r.get("tag_name")) and ver(r["tag_name"]) > INSTALLED]
    releases.sort(key=lambda r: ver(r["tag_name"]), reverse=True)
    b_state, b_shas, b_prs = fix_b_refs()
except Exception as e:
    print(f"ERROR|GitHub check failed: {e}")
    raise SystemExit

ready, partial = None, []
for r in releases:
    tag = r["tag_name"]
    a = tag_contains(tag, FIX_A_COMMIT) or changelog_mentions(tag, [193134, 197083])
    b = b_state == "closed" and (any(tag_contains(tag, s) for s in b_shas)
                                 or changelog_mentions(tag, sorted(b_prs)))
    if a:
        ready = tag
        break
    if a or b:
        partial.append(f"{tag}: updater fix {'yes' if a else 'no'}, Control UI fix {'yes' if b else 'no'}")

latest = releases[0]["tag_name"] if releases else "none newer than v2026.11.3"
if ready:
    print(f"READY|{ready}|Control UI #182744 is {b_state}; latest stable {latest}")
else:
    print(f"WAITING|{latest}|#182744 is {b_state or 'unknown'}"
          + (f"; partial: {'; '.join(partial)}" if partial else "; no newer stable release has the updater fix yet"))
PY
)

status=${result%%|*}
if [[ "$status" == "ERROR" ]]; then
  log "${result#*|}; will retry next week"
  echo "NO_REPLY"; exit 0
fi

last=$(cat "$STATE" 2>/dev/null || true)
log "$result"
if [[ "$result" == "$last" && -z "${FORCE:-}" ]]; then
  echo "NO_REPLY"; exit 0
fi
echo "$result" > "$STATE"

IFS='|' read -r status tag detail <<< "$result"
running=$(/home/user/.local/bin/openclaw --version 2>/dev/null | head -1)
case "$status" in
  READY)
    echo "✅ OpenClaw $tag is a stable release with updater fix #193134 (the 11.3 'Predecessor stop receipt' failure). Gateway is running $running. $detail.
Safe to plan the update; follow UPDATE_POLICY.md section 11 (quiet window, no DB observers). Nothing was changed by this check." ;;
  *)
    echo "🔎 OpenClaw fix watch: holding on $running. Latest stable: $tag. $detail.
Nothing was changed by this check." ;;
esac
