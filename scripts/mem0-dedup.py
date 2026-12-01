#!/usr/bin/env python3
"""Find duplicate mem0 memories, have Sonnet judge each pair, delete the redundant one, log everything.

Pipeline: candidate pairs (mem0 /search similarity >= 0.85, same probe as
mem0-dedup-candidates.py) -> Sonnet judges in batches -> delete only when the
judge says one memory fully subsumes the other -> append a record per decision
to ~/.openclaw/logs/mem0-dedup/dedup.jsonl (full text of every deleted memory,
so any delete can be restored via /add) and write a human summary per run.

Usage: mem0-dedup.py [--dry-run] [--max-delete N]   (default max 40 deletes/run)
"""
import json, os, subprocess, sys, time, importlib.util, urllib.request
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
LOGDIR = os.path.expanduser("~/.openclaw/logs/mem0-dedup")
MODEL = os.environ.get("DEDUP_MODEL", "sonnet")
BATCH = 12
spec = importlib.util.spec_from_file_location("cand", os.path.join(HERE, "mem0-dedup-candidates.py"))
cand = importlib.util.module_from_spec(spec); spec.loader.exec_module(cand)

PROMPT = """You judge pairs of stored memories about one user (Sami) for duplication.
For each pair decide:
- "duplicate_keep_a": A states everything B states (B adds nothing, no different date/number/name/step). Delete B.
- "duplicate_keep_b": same, B subsumes A. Delete A.
- "distinct": anything else: different facts, different dates or numbers, sequential steps, one adds detail the other lacks, a rule and its later exception, or any doubt. When unsure answer distinct.
Reply with ONLY a JSON array, one object per pair, in order: {"i":<index>,"verdict":"...","reason":"<=15 words"}.

PAIRS:
"""

def judge(batch):
    body = PROMPT + "\n".join(f"[{i}] A: {p['a_text']}\n    B: {p['b_text']}" for i, p in enumerate(batch))
    env = {k: v for k, v in os.environ.items()
           if "proxy" not in k.lower() and k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}
    r = subprocess.run(["claude", "-p", "--model", MODEL, "--output-format", "text"], input=body,
                       capture_output=True, text=True, timeout=600, env=env)
    out = r.stdout.strip()
    s, e = out.find("["), out.rfind("]")
    if s < 0 or e < s:
        raise RuntimeError("no JSON in judge output: " + (out or r.stderr)[:200])
    return {x["i"]: x for x in json.loads(out[s:e + 1])}

def main():
    dry = "--dry-run" in sys.argv
    maxdel = int(sys.argv[sys.argv.index("--max-delete") + 1]) if "--max-delete" in sys.argv else 40
    os.makedirs(LOGDIR, exist_ok=True)
    run = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    all_ = cand.http_json("GET", f"/all?user_id={cand.USER_ID}").get("memories", [])
    before = len(all_)
    live = {m["id"] for m in all_}
    seen, pairs = set(), []
    for m in all_:
        txt = m.get("content", "")
        if not txt.strip(): continue
        try:
            res = cand.http_json("POST", "/search", {"query": txt, "user_id": cand.USER_ID, "limit": cand.SEARCH_LIMIT})
        except Exception as e:
            print("search error", e); continue
        for c in res.get("results") or res.get("memories") or []:
            cid, sc = c.get("id"), c.get("score", 0)
            if not cid or cid == m["id"] or sc < cand.MATCH_THRESHOLD: continue
            k = tuple(sorted((m["id"], cid)))
            if k in seen: continue
            seen.add(k)
            pairs.append({"score": round(sc, 3), "a_id": m["id"], "a_text": txt, "b_id": cid, "b_text": c.get("content", c.get("memory", ""))})
    pairs.sort(key=lambda p: -p["score"])
    deleted, kept, errs, gone = 0, 0, 0, set()
    recs = []
    for i in range(0, len(pairs), BATCH):
        batch = pairs[i:i + BATCH]
        try:
            v = judge(batch)
        except Exception as e:
            errs += 1; print("judge error", e); continue
        for j, p in enumerate(batch):
            d = v.get(j, {"verdict": "distinct", "reason": "no verdict"})
            verdict = d.get("verdict", "distinct")
            rec = {"run": run, "ts": time.time(), "score": p["score"], "verdict": verdict, "reason": d.get("reason", ""),
                   "a_id": p["a_id"], "a_text": p["a_text"], "b_id": p["b_id"], "b_text": p["b_text"], "action": "kept_both"}
            if verdict in ("duplicate_keep_a", "duplicate_keep_b"):
                drop = p["b_id"] if verdict.endswith("a") else p["a_id"]
                if drop in gone or drop not in live:
                    rec["action"] = "skipped_already_gone"
                elif deleted >= maxdel:
                    rec["action"] = "skipped_cap"
                elif dry:
                    rec["action"] = "would_delete:" + drop
                else:
                    try:
                        urllib.request.urlopen(urllib.request.Request(f"{cand.MEM0_URL}/delete/{drop}", method="DELETE"), timeout=30).read()
                        rec["action"] = "deleted:" + drop; gone.add(drop); deleted += 1
                    except Exception as e:
                        rec["action"] = f"delete_failed:{e}"; errs += 1
            if rec["action"] == "kept_both": kept += 1
            recs.append(rec)
    with open(os.path.join(LOGDIR, "dedup.jsonl"), "a") as f:
        for r in recs: f.write(json.dumps(r) + "\n")
    after = cand.http_json("GET", f"/all?user_id={cand.USER_ID}").get("memories", [])
    lines = [f"mem0 dedup {run}{' (DRY RUN)' if dry else ''}: {len(pairs)} candidate pairs, {deleted} deleted, {kept} kept both, {errs} errors. Memories {before} -> {len(after)}."]
    for r in recs:
        if r["action"].startswith(("deleted", "would_delete")):
            drop = r["action"].split(":")[1]
            t = r["a_text"] if drop == r["a_id"] else r["b_text"]
            lines.append(f"- {r['action'].split(':')[0]} {drop[:8]} ({r['reason']}): {t[:140]}")
    open(os.path.join(LOGDIR, f"summary_{run}.txt"), "w").write("\n".join(lines) + "\n")
    print("\n".join(lines))
    return 1 if errs else 0

if __name__ == "__main__":
    sys.exit(main())
