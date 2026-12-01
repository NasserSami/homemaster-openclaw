#!/usr/bin/env python3
"""Find likely-duplicate mem0 memories and print them for human/agent review.

Read-only: this script never deletes anything. It exists to turn an O(n^2)
"read every memory and judge for duplicates" pass into a short list of
candidate pairs, using mem0's own /search as a fast similarity probe.

A high similarity score is necessary but not sufficient for "duplicate" —
e.g. sequential steps of the same procedure ("step 1" vs "step 2") score
high because they share topic/phrasing while being distinct facts. Actual
deletion requires reading both full texts and confirming true redundancy;
that judgment call is left to whoever (or whatever agent) reviews this
output — see scripts/RESTORE.md style caution: mem0 deletes are effectively
permanent.
"""
import json
import os
import sys
import time
import urllib.request

MEM0_URL = os.environ.get("MEM0_URL", "http://localhost:8888")
USER_ID = "sami"
MATCH_THRESHOLD = float(os.environ.get("MATCH_THRESHOLD", "0.85"))
SEARCH_LIMIT = 5
JUDGED_LOG = os.environ.get("DEDUP_LOG", "/home/user/.openclaw/logs/mem0-dedup/dedup.jsonl")


def load_judged_pairs():
    """Pairs already judged by a previous review (kept both or deleted) are
    skipped so the weekly review only sees genuinely new candidates (2026-10-28)."""
    judged = set()
    try:
        with open(JUDGED_LOG) as fh:
            for line in fh:
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                a, b = rec.get("a_id"), rec.get("b_id")
                if a and b:
                    judged.add(tuple(sorted((a, b))))
    except FileNotFoundError:
        pass
    return judged


def log(msg):
    print(f"[mem0-dedup-candidates] {msg}", flush=True)


def http_json(method, path, payload=None, timeout=45, retries=1):
    last_err = None
    for attempt in range(retries + 1):
        try:
            data = json.dumps(payload).encode() if payload is not None else None
            headers = {"Content-Type": "application/json"} if data else {}
            req = urllib.request.Request(f"{MEM0_URL}{path}", data=data, headers=headers, method=method)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.load(resp)
        except Exception as e:
            last_err = e
            if attempt < retries:
                time.sleep(3)
    raise last_err


def main():
    all_resp = http_json("GET", f"/all?user_id={USER_ID}")
    memories = all_resp.get("memories", [])
    total = len(memories)
    if total == 0:
        log("no memories found")
        return 0

    seen_pairs = set()
    judged = load_judged_pairs()
    skipped_judged = 0
    pairs = []
    errors = 0

    for mem in memories:
        mem_id = mem["id"]
        content = mem.get("content", "")
        if not content.strip():
            continue
        try:
            res = http_json("POST", "/search", {"query": content, "user_id": USER_ID, "limit": SEARCH_LIMIT, "hybrid": False})
        except Exception as e:
            log(f"ERROR: search failed for {mem_id}: {e}")
            errors += 1
            continue

        candidates = res.get("results") or res.get("memories") or []
        for cand in candidates:
            cand_id = cand.get("id")
            score = cand.get("score", 0)
            if not cand_id or cand_id == mem_id or score < MATCH_THRESHOLD:
                continue
            pair_key = tuple(sorted((mem_id, cand_id)))
            if pair_key in seen_pairs:
                continue
            seen_pairs.add(pair_key)
            if pair_key in judged:
                skipped_judged += 1
                continue
            cand_content = cand.get("content", cand.get("memory", ""))
            pairs.append((score, mem_id, content, cand_id, cand_content))

    pairs.sort(key=lambda p: -p[0])

    if skipped_judged:
        log(f"skipped {skipped_judged} pair(s) already judged in a previous review")
    if not pairs:
        log(f"no new duplicate candidates found ({total} memories, threshold {MATCH_THRESHOLD})")
        return 1 if errors else 0

    log(f"{len(pairs)} candidate pair(s) out of {total} memories (threshold {MATCH_THRESHOLD}):")
    for score, id_a, text_a, id_b, text_b in pairs:
        print(json.dumps({
            "score": round(score, 3),
            "a_id": id_a,
            "a_text": text_a,
            "b_id": id_b,
            "b_text": text_b,
        }))

    if errors:
        log(f"completed with {errors} search error(s)")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
