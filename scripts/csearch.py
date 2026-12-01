#!/usr/bin/env python3
"""Browser search fallback via Camoufox (when Tavily is out of quota and curl gets captchas).
Usage: csearch.py [--engine ddg|bing|google] "query 1" "query 2" ...
Run with the proxy env unset. Prints title | url | snippet per result."""
import sys, time, urllib.parse
from camoufox.sync_api import Camoufox

args = sys.argv[1:]
engine = "ddg"
if args and args[0] == "--engine":
    engine = args[1]; args = args[2:]

def run(page, q):
    if engine == "bing":
        page.goto("https://www.bing.com/search?setlang=en&cc=CA&q=" + urllib.parse.quote_plus(q), timeout=45000)
        page.wait_for_timeout(2500)
        items = page.eval_on_selector_all("li.b_algo", """els => els.map(e => ({t:(e.querySelector('h2')||{}).innerText||'', u:(e.querySelector('h2 a')||{}).href||'', s:(e.querySelector('.b_caption p, .b_lineclamp2, .b_lineclamp3, .b_lineclamp4')||{}).innerText||''}))""")
    elif engine == "google":
        page.goto("https://www.google.com/search?hl=en&q=" + urllib.parse.quote_plus(q), timeout=45000)
        page.wait_for_timeout(2500)
        items = page.eval_on_selector_all("div.g, div.MjjYud", """els => els.map(e => ({t:(e.querySelector('h3')||{}).innerText||'', u:(e.querySelector('a')||{}).href||'', s:(e.querySelector('.VwiC3b')||{}).innerText||''}))""")
    else:
        page.goto("https://duckduckgo.com/?ia=web&q=" + urllib.parse.quote_plus(q), timeout=45000)
        page.wait_for_timeout(3500)
        items = page.eval_on_selector_all("article[data-testid=result]", """els => els.map(e => ({t:(e.querySelector('h2')||{}).innerText||'', u:(e.querySelector('a[data-testid=result-title-a]')||e.querySelector('a')||{}).href||'', s:(e.querySelector('[data-result=snippet]')||{}).innerText||''}))""")
    print(f"### {q}")
    items = [i for i in items if i.get("t")]
    if not items:
        print("(no results) title=", page.title())
        print(page.inner_text("body")[:1500])
    for i in items[:10]:
        print(f"- {i['t'].strip()} | {i['u']}\n    {i['s'].strip()[:280]}")
    print()

with Camoufox(headless=True, humanize=True) as b:
    p = b.new_page()
    for q in args:
        try:
            run(p, q)
        except Exception as e:
            print(f"### {q}\nERROR {e}\n")
        time.sleep(4)
