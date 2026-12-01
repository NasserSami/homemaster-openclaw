#!/usr/bin/env python3
"""Web research via Gemini + Google Search grounding (fallback when Tavily is out of quota).
Usage: gsearch.py "question" [--model gemini-2.5-flash]
Prints the answer plus the grounding source URLs. Never prints the key."""
import json, os, sys, urllib.request

def key():
    k = os.environ.get("GEMINI_API_KEY")
    if k:
        return k
    for line in open(os.path.expanduser("~/.openclaw/.env")):
        if line.startswith("GEMINI_API_KEY="):
            return line.split("=", 1)[1].strip().strip('"').strip("'")
    sys.exit("no GEMINI_API_KEY")

def main():
    args = sys.argv[1:]
    model = "gemini-3.8-flash"
    if "--model" in args:
        i = args.index("--model"); model = args[i + 1]; del args[i:i + 2]
    q = " ".join(args)
    body = {"contents": [{"parts": [{"text": q}]}], "tools": [{"google_search": {}}]}
    req = urllib.request.Request(
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
        data=json.dumps(body).encode(), headers={"Content-Type": "application/json", "x-goog-api-key": key()})
    try:
        r = json.load(urllib.request.urlopen(req, timeout=120))
    except urllib.error.HTTPError as e:
        sys.exit(f"HTTP {e.code}: {e.read()[:300]!r}")
    c = r["candidates"][0]
    print("".join(p.get("text", "") for p in c.get("content", {}).get("parts", [])))
    g = c.get("groundingMetadata", {})
    if g.get("webSearchQueries"):
        print("\nQUERIES:", "; ".join(g["webSearchQueries"]))
    for ch in g.get("groundingChunks", [])[:12]:
        w = ch.get("web", {})
        print("SRC:", w.get("title"), w.get("uri"))

if __name__ == "__main__":
    main()
