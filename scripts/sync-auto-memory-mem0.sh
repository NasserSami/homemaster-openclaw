#!/usr/bin/env bash
# Nightly sync between the platform auto-memory files and mem0.
#
# Roles (kept distinct on purpose — this is NOT a full two-way mirror):
#   - mem0                     = source of truth for atomic facts, semantic recall
#   - auto-memory/*.md         = hand-curated structured narratives (project/feedback/
#                                reference/user files). This script never rewrites them.
#   - reference_mem0_mirror.md = auto-generated flat dump of every mem0 fact, for
#                                transparency/grep. Fully overwritten each run.
#
# Two passes:
#   1. Backfill: each curated file is split into paragraph/bullet chunks; any chunk
#      with no close semantic match in mem0 is pushed in, so nothing written only
#      to files is ever lost.
#   2. Mirror: rewrite reference_mem0_mirror.md from current mem0 state.
#
# State: .mem0-sync-manifest.json (v2) — per file, the sha256 of its extracted
#   content plus the hashes of chunks already handled. Unchanged files are skipped
#   without any network call; in a changed file, only new/edited chunks are checked.
#
# Tombstones: .mem0-sync-tombstones.txt — one case-insensitive substring per line
#   (# starts a comment). Chunks containing a tombstone are never (re-)added, so a
#   fact deliberately deleted from mem0 can't be resurrected by the backfill.
#
# Exit codes: 0 = clean, 1 = one or more errors (cron flags the run as failed).
set -euo pipefail

MEM_DIR="${AUTO_MEM_DIR:-/home/user/.claude/projects/-home-user--openclaw-workspace/memory}"

# Single-instance lock: a manual run overlapping the nightly cron must not
# interleave manifest writes. fd 9 is inherited by python, held until exit.
exec 9>"$MEM_DIR/.mem0-sync.lock"
if ! flock -n 9; then
  echo "[sync-auto-memory-mem0] another instance is already running — skipping"
  exit 0
fi

AUTO_MEM_DIR="$MEM_DIR" exec python3 - << 'PYEOF'
import datetime
import hashlib
import json
import os
import re
import sys
import time
import urllib.request

MEM_DIR = os.environ["AUTO_MEM_DIR"]
MANIFEST_FILE = os.path.join(MEM_DIR, ".mem0-sync-manifest.json")
MIRROR_FILE = os.path.join(MEM_DIR, "reference_mem0_mirror.md")
TOMBSTONE_FILE = os.path.join(MEM_DIR, ".mem0-sync-tombstones.txt")
MEM0_URL = os.environ.get("MEM0_URL", "http://localhost:8888")
USER_ID = "sami"
MATCH_THRESHOLD = 0.80   # cosine score above which a chunk counts as already in mem0
MAX_CHUNK_CHARS = 2000   # cap on any single chunk (same text is searched and added)
MIN_CHUNK_CHARS = 30     # shorter than this carries no standalone fact — skipped
MAX_CONSECUTIVE_NET_ERRORS = 3  # mem0 stopped responding mid-run — abort the pass
SKIP_FILES = {"MEMORY.md", os.path.basename(MIRROR_FILE)}


def log(msg):
    print(f"[sync-auto-memory-mem0] {msg}", flush=True)


def http_json(path, payload=None, timeout=45, retries=1):
    """POST payload (or GET if None) to mem0 and parse the JSON response.
    Retries transient failures, then raises."""
    last_err = None
    for attempt in range(retries + 1):
        try:
            data = json.dumps(payload).encode() if payload is not None else None
            headers = {"Content-Type": "application/json"} if data else {}
            req = urllib.request.Request(f"{MEM0_URL}{path}", data=data, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.load(resp)
        except Exception as e:
            last_err = e
            if attempt < retries:
                time.sleep(3)
    raise last_err


def atomic_write(path, text):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def load_manifest():
    try:
        with open(MANIFEST_FILE, encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict) and d.get("version") == 2 and isinstance(d.get("files"), dict):
            return d["files"]
        log("manifest is from an older version — starting fresh "
            "(safe: the already-present check prevents duplicate posts)")
    except FileNotFoundError:
        pass
    except Exception:
        log("WARNING: manifest unreadable — starting fresh")
    return {}


def save_manifest(files):
    atomic_write(MANIFEST_FILE, json.dumps({"version": 2, "files": files}, indent=1) + "\n")


def load_tombstones():
    try:
        with open(TOMBSTONE_FILE, encoding="utf-8") as f:
            return [ln.strip().lower() for ln in f
                    if ln.strip() and not ln.strip().startswith("#")]
    except FileNotFoundError:
        return []


def extract(path):
    """Return (description, body) with YAML frontmatter stripped."""
    with open(path, encoding="utf-8") as f:
        text = f.read()
    m = re.match(r"^---\n(.*?)\n---\n(.*)$", text, re.DOTALL)
    if not m:
        return "", text.strip()
    desc = ""
    for line in m.group(1).splitlines():
        if line.strip().startswith("description:"):
            desc = line.split(":", 1)[1].strip().strip('"')
            break
    return desc, m.group(2).strip()


BULLET_RE = re.compile(r"^\s*([-*+]|\d+[.)])\s+")


def chunk_body(desc, body):
    """Split a file body into atomic fact-sized chunks (paragraphs; bullet lists
    become one chunk per item). Each chunk is prefixed with the file's description
    so a bare bullet still carries its context into mem0. The prefixed text is what
    gets both searched and added — check and post always see the same content."""
    raw = []
    for block in re.split(r"\n\s*\n", body):
        current = []
        for line in block.splitlines():
            if BULLET_RE.match(line) and current:
                raw.append("\n".join(current))
                current = [line]
            else:
                current.append(line)
        if current:
            raw.append("\n".join(current))

    prefix = desc.rstrip(".") + ". " if desc else ""
    chunks = []
    for c in raw:
        c = re.sub(r"^#+\s*", "", c.strip())  # heading marks add nothing semantically
        bare = BULLET_RE.sub("", c)
        if len(bare) < MIN_CHUNK_CHARS:
            continue
        chunks.append((prefix + c)[:MAX_CHUNK_CHARS])
    return chunks


def best_score(text):
    data = http_json("/search", {"query": text, "user_id": USER_ID, "limit": 1})
    results = data.get("results", [])
    return float(results[0]["score"]) if results else 0.0


# --- Preflight: fail fast (and non-zero) if mem0 is down, instead of eating a
# 45s timeout per chunk and reporting a half-done run.
try:
    http_json("/search", {"query": "healthcheck", "user_id": USER_ID, "limit": 1},
              timeout=10, retries=1)
except Exception as e:
    log(f"ERROR: mem0 at {MEM0_URL} is unreachable ({e}) — aborting, nothing synced")
    sys.exit(1)

old_files = load_manifest()
new_files = {}
tombstones = load_tombstones()

backfilled = present = unchanged = tombstoned = errors = 0
consecutive_net_errors = 0
aborted = False

# --- Pass 1: backfill curated file chunks -> mem0 ---
for name in sorted(f for f in os.listdir(MEM_DIR)
                   if f.endswith(".md") and f not in SKIP_FILES):
    desc, body = extract(os.path.join(MEM_DIR, name))
    fhash = hashlib.sha256((desc + "\n" + body).encode()).hexdigest()
    prev = old_files.get(name, {})

    if prev.get("hash") == fhash:
        unchanged += 1
        new_files[name] = prev
        continue

    prev_chunks = set(prev.get("chunks", []))
    synced_chunks = []
    file_ok = True

    for chunk in chunk_body(desc, body):
        chash = hashlib.sha256(chunk.encode()).hexdigest()
        if chash in prev_chunks:
            synced_chunks.append(chash)
            continue
        if any(t in chunk.lower() for t in tombstones):
            tombstoned += 1
            synced_chunks.append(chash)
            continue
        try:
            score = best_score(chunk)
            consecutive_net_errors = 0
        except Exception:
            errors += 1
            file_ok = False
            consecutive_net_errors += 1
            log(f"WARNING: mem0 search failed for a chunk of {name} — will retry next run")
            if consecutive_net_errors >= MAX_CONSECUTIVE_NET_ERRORS:
                aborted = True
                break
            continue
        if score >= MATCH_THRESHOLD:
            present += 1
            synced_chunks.append(chash)
            continue
        try:
            http_json("/add", {"content": chunk, "user_id": USER_ID})
            consecutive_net_errors = 0
            backfilled += 1
            synced_chunks.append(chash)
            log(f"backfilled from {name}: {chunk[:100]!r}")
        except Exception:
            errors += 1
            file_ok = False
            consecutive_net_errors += 1
            log(f"WARNING: mem0 add failed for a chunk of {name} — will retry next run")
            if consecutive_net_errors >= MAX_CONSECUTIVE_NET_ERRORS:
                aborted = True
                break

    # Only record the file hash when every chunk was handled, so failures are
    # retried next run; successfully synced chunks are remembered either way.
    entry = {"chunks": synced_chunks}
    if file_ok:
        entry["hash"] = fhash
    new_files[name] = entry

    # Persist progress after each file (merged with unprocessed entries) so a
    # mid-run kill loses nothing.
    save_manifest({**old_files, **new_files})

    if aborted:
        log("ERROR: mem0 stopped responding mid-run — aborting backfill pass")
        break

if aborted:
    save_manifest({**old_files, **new_files})
else:
    # Full pass completed: keep only files that still exist (prunes stale entries).
    save_manifest(new_files)

# --- Pass 2: regenerate flat mirror of current mem0 state ---
try:
    data = http_json(f"/all?user_id={USER_ID}", timeout=30, retries=1)
    memories = data.get("memories", [])

    # Shrink guard: if mem0 suddenly reports far fewer facts than the last mirror
    # (API change, empty collection after a bad restore), keep the old mirror and
    # flag the run instead of silently clobbering the only readable snapshot.
    try:
        with open(MIRROR_FILE, encoding="utf-8") as f:
            old_count = sum(1 for ln in f if ln.startswith("- "))
    except FileNotFoundError:
        old_count = 0
    if old_count >= 10 and len(memories) < old_count * 0.5:
        log(f"ERROR: mem0 returned {len(memories)} facts but the mirror has {old_count} — "
            "keeping old mirror; investigate mem0 state before trusting this")
        errors += 1
    else:
        now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
        lines = [
            "---",
            "name: reference_mem0_mirror",
            'description: "Auto-generated flat mirror of all mem0 facts — do not hand-edit, regenerated nightly"',
            "metadata:",
            "  type: reference",
            "---",
            "",
            f"Auto-generated by sync-auto-memory-mem0.sh at {now}. This file is fully "
            "overwritten every night — mem0 is the source of truth, this is just a "
            "readable/greppable snapshot of it.",
            "",
        ]
        for m in memories:
            lines.append("- " + " ".join(str(m.get("content", "")).split()))
        atomic_write(MIRROR_FILE, "\n".join(lines) + "\n")
        log(f"Mirrored {len(memories)} mem0 facts to {MIRROR_FILE}")
except Exception as e:
    log(f"ERROR: mirror regeneration failed ({e}) — old mirror left in place")
    errors += 1

log(f"Done. Backfilled: {backfilled}, already-present: {present}, "
    f"unchanged-skipped: {unchanged}, tombstoned: {tombstoned}, errors: {errors}")
sys.exit(1 if errors else 0)
PYEOF
