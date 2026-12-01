---
name: maxx-scanner
description: Manage the Maxx.ca automated lot scanner and watchlist, and analyze individual lots. Use when Sami asks to add, remove, or edit items on the Maxx watchlist; run the scanner manually; clear seen lots; check or set the scan schedule; or troubleshoot missed alerts. Also use when Sami provides a Maxx.ca lot number or URL and wants a bid analysis (max bid thresholds at 70%, 60%, 50% off MSRP factoring in the 20% buyer's premium). Also use when Sami mentions searching for specific products on Maxx.ca and wants to be notified automatically.
---

# Maxx Scanner

Automated scanner for Maxx.ca auction lots. Runs on a schedule, alerts via Telegram when new matching lots appear, and auto-adds them to the Maxx.ca watchlist.

## Key Files

- `scripts/maxx_scanner.sh` — Main scanner; edit `WATCHES` array here
- `scripts/maxx_scanner_seen.txt` — State file; lot IDs already alerted (delete lines to re-alert)
- `scripts/bid_calc.sh <MSRP>` — Outputs max bid thresholds at 70/60/50% off after 20% buyer's premium

## Watch Entry Format

Each entry in the `WATCHES` array follows this pipe-delimited format:

```
"SEARCH_QUERY|TITLE_FILTER_REGEX|ALERT_LABEL"
```

- **SEARCH_QUERY** — term sent to Maxx.ca search (keep broad; filtering happens next)
- **TITLE_FILTER_REGEX** — Perl regex applied case-insensitively to result titles; only matching titles are alerted
- **ALERT_LABEL** — friendly name shown in the Telegram message

Example:
```bash
"macbook pro|macbook\s+pro\s+(14|16)|MacBook Pro 14/16"
```

## Common Tasks

### Add a watch item

Edit `scripts/maxx_scanner.sh` and append a new line to `WATCHES`:

```bash
WATCHES=(
  "existing entry|...|..."
  "new search term|new\s+regex|Friendly Label"
)
```

### Remove a watch item

Delete the corresponding line from the `WATCHES` array. The seen-state file keeps old lot IDs so previously-alerted lots won't resurface.

### Run scanner manually

```bash
bash /home/user/.openclaw/workspace/scripts/maxx_scanner.sh
```

Check output in `/tmp/maxx_scanner.log` (only written when no new lots found).

### Clear seen state (re-alert on all matching lots)

```bash
> /home/user/.openclaw/workspace/scripts/maxx_scanner_seen.txt
```

Or remove specific lot IDs by editing the file directly.

### Check / set scan schedule

List OpenClaw cron jobs and look for `maxx_scanner`. To add a schedule, use the `cron` tool to create a job that runs `bash .../maxx_scanner.sh` on the desired interval (e.g., every 6 hours).

## Lot Analysis

When Sami provides a lot number or URL, run a full bid analysis:

### Steps 1, 2, and 3 — all in parallel

**Fire Step 1, Step 2, and Step 3 in the same response turn.** None of them depend on each other:
- Step 1 is an unauthenticated curl/fetch of the lot page
- Step 2 is a separate authenticated curl sequence (login → fetch → listing history)
- Step 3 is a web search for retail MSRP

Do not wait for any one to finish before launching the others. All three network operations can be in-flight simultaneously. Collect their results before moving to Step 4.

### Step 1: Fetch the lot page via Playwright or curl

URL pattern: `https://www.maxx.ca/Event/LotDetails/{LOT_ID}`

**If Sami sent a screenshot of the lot page — skip Playwright entirely.** Read the Value, Current Bid, title, and condition from the screenshot directly, then proceed to Step 2.

**If no screenshot:** Use curl first (faster, no browser spin-up). The "Value" field is JS-rendered and won't appear in a raw curl response — if it's missing, note that and rely on the Step 3 retail search for MSRP. Only fall back to Playwright if curl returns an empty/blocked page.

Always set `--max-time 15` on every curl call. If a request times out, move on rather than retrying.

**Value field CSS class:** `div.col-12.value-savings.listing-border-spacer` — only visible in JS-rendered pages or screenshots.

From the page, extract:
- Title, condition, model number
- **"Value" field** — Maxx-provided retail CAD value. Use as the primary MSRP reference.
- **"Savings" and "Discount"** fields — shown alongside Value as confirmation
- **Current Bid**, next bid amount, bid count, watchers, and closing date/time
- Listing images (download and view — brands are rarely in the text)

### Step 2: Fetch the lot page (authenticated) for bid status

Maxx requires login to see current bids and listing history. Use the same auth flow as `maxx_scanner.sh` (cookie-based login) to fetch the same URL and extract:
- Current high bid
- Number of bids placed
- Time remaining / closing time

```bash
VAULT_KEY=$(cat ~/.vault_key)
COOKIE_FILE="/tmp/maxx_lot_cookies.txt"
BOT_TOKEN=$(grep TELEGRAM_BOT_TOKEN ~/.openclaw/.env | cut -d= -f2)
MAXX_EMAIL=$(openssl enc -d -aes-256-cbc -pbkdf2 -in ~/.credentials.vault -pass pass:"$VAULT_KEY" 2>/dev/null \
  | python3 -c "import json,sys; d=json.load(sys.stdin); print(d['maxx']['email'])")
MAXX_PASS=$(openssl enc -d -aes-256-cbc -pbkdf2 -in ~/.credentials.vault -pass pass:"$VAULT_KEY" 2>/dev/null \
  | python3 -c "import json,sys; d=json.load(sys.stdin); print(d['maxx']['password'])")

curl -s --max-time 15 -c "$COOKIE_FILE" -b "$COOKIE_FILE" \
  -X POST "https://www.maxx.ca/Account/LogOn" \
  -H "Content-Type: application/x-www-form-urlencoded" \
  --data-urlencode "username=$MAXX_EMAIL" \
  --data-urlencode "password=$MAXX_PASS" \
  --data "returnUrl=%2F&rememberMe=True" -L -o /dev/null

HTML=$(curl -s --max-time 15 -c "$COOKIE_FILE" -b "$COOKIE_FILE" \
  "https://www.maxx.ca/Event/LotDetails/{LOT_ID}")

rm -f "$COOKIE_FILE"
```

The `/Listing/History/{LISTING_ID}?currency=CAD` endpoint (where LISTING_ID is `data-listingid` from the lot page, NOT the lot ID) returns an HTML fragment with starting bid, current bid, bid count, and full bid history table. This is the most reliable way to get real-time bid data.

### Step 3: Determine MSRP (run in parallel with Step 1)

Always do both steps regardless of whether the lot Value is present:

1. **Check the lot's "Value" field** (JS-rendered, from screenshot or Playwright) — use as primary reference
2. **Web-search Canadian retail price** for the exact model — always cross-reference even when Maxx provides a value, since Maxx values can be inflated or outdated

If Maxx value and retail research differ significantly, note both and use the more conservative (lower) figure for bid thresholds. If Maxx value is not available, use researched retail price alone.

### Step 4: Run bid_calc.sh

```bash
bash /home/user/.openclaw/workspace/skills/maxx-scanner/scripts/bid_calc.sh <MSRP>
```

### Step 5: Report back

Include:
- Product name + condition
- Current bid / number of bids / time remaining
- MSRP used + source (lot-provided or researched)
- Bid thresholds for 70%, 60%, 50% off
- Any condition notes that affect value

### Bid formula (for reference)

```
max_bid = MSRP × (1 - discount%) ÷ 1.20
```

Example at $999 MSRP:
- 80% off → bid ≤ $166.50 (pay $199.80 total)
- 70% off → bid ≤ $249.75 (pay $299.70 total)
- 60% off → bid ≤ $333.00 (pay $399.60 total)
- 50% off → bid ≤ $416.25 (pay $499.50 total)

## HTML Parsing — Known Gotchas

The search results page HTML has two tricky properties. Get these wrong and the parser silently returns nothing:

**1. Pass HTML via temp file, not bash variable or heredoc**

`echo "$HTML" | python3 - <<'PYEOF'` looks correct but is broken — bash can't both pipe to stdin AND use a heredoc for stdin at the same time. The heredoc wins and the HTML never reaches Python. Also, large HTML pages exceed OS argument length limits when passed as `sys.argv[1]`.

Correct pattern used in `maxx_scanner.sh`:
```bash
HTML_FILE=$(mktemp)
PY_SCRIPT=$(mktemp --suffix=.py)
curl ... > "$HTML_FILE"
cat > "$PY_SCRIPT" <<'PYEOF'
# python script here, reads sys.stdin
PYEOF
python3 "$PY_SCRIPT" < "$HTML_FILE"
rm -f "$HTML_FILE" "$PY_SCRIPT"
```

**2. Split by listing block to get correct lot ID + listing ID pairs**

The `data-listingid` on the container div and the lot ID in the `href` are different numbers. A single regex spanning across listing blocks picks up wrong lot IDs. Split the HTML on `data-listingid=` boundaries first, then extract from each block:

```python
import re, sys
html = sys.stdin.read()
blocks = re.split(r'(?=data-listingid=")', html)
seen = set()
for block in blocks:
    lid_m = re.match(r'data-listingid="(\d+)"', block)
    if not lid_m:
        continue
    listing_id = lid_m.group(1)
    lot_m = re.search(r'href="/Event/LotDetails/(\d+)/', block)
    title_m = re.search(r'class="listing-link"[^>]*title="([^"]+)"', block)
    if lot_m and title_m:
        lot_id = lot_m.group(1)
        title = title_m.group(1)
        if lot_id not in seen:
            seen.add(lot_id)
            print(f"{lot_id}|{listing_id}|{title}")
```

## Notes

- Credentials come from `~/.credentials.vault` (AES-256-CBC encrypted, key at `~/.vault_key`)
- Telegram bot token from `~/.openclaw/.env` (`TELEGRAM_BOT_TOKEN`)
- Scanner logs to `/tmp/maxx_scanner.log` only on "no new lots" runs; errors surface via `set -euo pipefail`
- Always download and view listing images when Sami sends a Maxx.ca lot URL — brands are rarely listed in the description
