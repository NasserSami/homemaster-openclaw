#!/usr/bin/env python3
"""DuckDuckGo HTML search fallback (when Tavily/web_search is out of quota).
Usage: ddg.py "query" [N]   -> prints title | url | snippet per result."""
import html, re, subprocess, sys, time, urllib.parse

q = sys.argv[1]
n = int(sys.argv[2]) if len(sys.argv) > 2 else 8
ua = "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0"
url = "https://html.duckduckgo.com/html/?q=" + urllib.parse.quote_plus(q)
page = subprocess.run(["curl", "-s", "-m", "25", "-A", ua, url], capture_output=True, text=True).stdout
if "anomaly" in page.lower() and "result__a" not in page:
    sys.exit("DDG captcha/anomaly page")
strip = lambda s: html.unescape(re.sub(r"<[^>]+>", "", s)).strip()
blocks = re.findall(r'class="result__a" href="([^"]+)"[^>]*>(.*?)</a>.*?class="result__snippet"[^>]*>(.*?)</a>', page, re.S)
for href, title, snip in blocks[:n]:
    m = re.search(r"uddg=([^&]+)", href)
    u = urllib.parse.unquote(m.group(1)) if m else href
    print(f"- {strip(title)} | {u}\n    {strip(snip)[:300]}")
if not blocks:
    print("(no results)")
time.sleep(3)
