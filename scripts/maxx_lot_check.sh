#!/bin/bash
# Maxx.ca on-demand single-lot checker — fetches one lot page by URL or lot ID,
# reports title/condition/value/current bid/end date via Telegram, and adds it
# to your watchlist. Companion to maxx_scanner.sh (which handles the recurring
# keyword-based watch list); this one is for "check this specific lot" requests.
#
# Usage: maxx_lot_check.sh <lot-url-or-id>
#   maxx_lot_check.sh https://www.maxx.ca/Event/LotDetails/771320979
#   maxx_lot_check.sh 771320979

set -euo pipefail

if [[ $# -lt 1 ]]; then
  echo "Usage: $0 <lot-url-or-id>" >&2
  exit 1
fi

VAULT_KEY=$(cat ~/.vault_key)
COOKIE_FILE=$(mktemp /tmp/maxx_lot_check_cookies.XXXXXX)
BOT_TOKEN=$(grep TELEGRAM_BOT_TOKEN ~/.openclaw/.env | cut -d= -f2)
CHAT_ID="<TELEGRAM_CHAT_ID>"
BASE_URL="https://www.maxx.ca"

# Accept either a full URL or a bare lot ID
LOT_ID=$(echo "$1" | grep -oE '[0-9]+' | head -1)
if [[ -z "$LOT_ID" ]]; then
  echo "Could not extract a lot ID from: $1" >&2
  exit 1
fi
LOT_URL="$BASE_URL/Event/LotDetails/$LOT_ID"

cleanup() { rm -f "$COOKIE_FILE"; }
trap cleanup EXIT

# Read Maxx credentials from vault
MAXX_EMAIL=$(openssl enc -d -aes-256-cbc -pbkdf2 -in ~/.credentials.vault -pass pass:"$VAULT_KEY" 2>/dev/null \
  | python3 -c "import json,sys; d=json.load(sys.stdin); print(d['maxx']['email'])")
MAXX_PASS=$(openssl enc -d -aes-256-cbc -pbkdf2 -in ~/.credentials.vault -pass pass:"$VAULT_KEY" 2>/dev/null \
  | python3 -c "import json,sys; d=json.load(sys.stdin); print(d['maxx']['password'])")

# Log in
curl -s --max-time 15 -c "$COOKIE_FILE" -b "$COOKIE_FILE" \
  -X POST "$BASE_URL/Account/LogOn" \
  -H "User-Agent: Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36" \
  -H "Content-Type: application/x-www-form-urlencoded" \
  --data-urlencode "username=$MAXX_EMAIL" \
  --data-urlencode "password=$MAXX_PASS" \
  --data "returnUrl=%2F&rememberMe=True" \
  -L -o /dev/null

HTML_FILE=$(mktemp /tmp/maxx_lot_check_html.XXXXXX)
curl -s --max-time 15 -c "$COOKIE_FILE" -b "$COOKIE_FILE" \
  "$LOT_URL" \
  -H "User-Agent: Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36" \
  -o "$HTML_FILE"

PY_SCRIPT=$(mktemp /tmp/maxx_lot_check_parser.XXXXXX.py)
cat > "$PY_SCRIPT" <<'PYEOF'
import re, sys, json

html = open(sys.argv[1], encoding="utf-8", errors="replace").read()

def find(pattern, default=None, flags=re.S):
    m = re.search(pattern, html, flags)
    return m.group(1).strip() if m else default

result = {}
result["title"] = find(r'<h1 class="detail__title">\s*(.*?)\s*<img', "")
result["title"] = re.sub(r'\s+', ' ', result["title"]).strip()

result["condition"] = find(r'<span class="detail__condition">\s*(?:<strong[^>]*>.*?</strong>\s*)?(.*?)\s*(?:<span class="sub-condition">|</span>)')
if result["condition"]:
    result["condition"] = re.sub(r'\s+', ' ', result["condition"]).strip()

result["value"] = find(r'data-msrp="(\d+)"')
result["current_bid"] = find(r'awe-rt-CurrentPrice">\s*\$<span class="NumberPart">([\d,]+)</span>')
result["min_next_bid"] = find(r'Bidding_Listing_MinPrice awe-rt-MinimumBid">\s*\$<span class="NumberPart">([\d,]+)</span>')
result["ends_on"] = find(r'<h6 class="detail-subtitle">Auction Ends On</h6>\s*([^<]+?)\s*<small>')
result["listing_id"] = find(r'name="ListingID"[^>]*value="(\d+)"')
result["is_fixed_price"] = "BuyNowPrice" in html and result["current_bid"] is None

print(json.dumps(result))
PYEOF

INFO_JSON=$(python3 "$PY_SCRIPT" "$HTML_FILE")
rm -f "$PY_SCRIPT" "$HTML_FILE"

TITLE=$(echo "$INFO_JSON" | python3 -c "import json,sys; print(json.load(sys.stdin).get('title') or '(title not found)')")
CONDITION=$(echo "$INFO_JSON" | python3 -c "import json,sys; print(json.load(sys.stdin).get('condition') or 'Unknown')")
VALUE=$(echo "$INFO_JSON" | python3 -c "import json,sys; v=json.load(sys.stdin).get('value'); print(f'\${v}' if v else 'N/A')")
CURRENT_BID=$(echo "$INFO_JSON" | python3 -c "import json,sys; v=json.load(sys.stdin).get('current_bid'); print(f'\${v}' if v else 'N/A')")
MIN_NEXT_BID=$(echo "$INFO_JSON" | python3 -c "import json,sys; v=json.load(sys.stdin).get('min_next_bid'); print(f'\${v}' if v else 'N/A')")
ENDS_ON=$(echo "$INFO_JSON" | python3 -c "import json,sys; print(json.load(sys.stdin).get('ends_on') or 'Unknown')")
LISTING_ID=$(echo "$INFO_JSON" | python3 -c "import json,sys; print(json.load(sys.stdin).get('listing_id') or '')")

if [[ -z "$LISTING_ID" ]]; then
  echo "Could not parse lot page (listing ID not found) — the lot may not exist or the page structure changed: $LOT_URL" >&2
  exit 1
fi

# Add to watchlist
curl -s --max-time 15 -c "$COOKIE_FILE" -b "$COOKIE_FILE" \
  "$BASE_URL/Listing/AddWatch/$LISTING_ID" \
  -H "User-Agent: Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36" \
  -H "Referer: $LOT_URL" \
  -L -o /dev/null

MESSAGE=$(printf 'Maxx.ca lot check:\n\n%s\nCondition: %s\nValue: %s\nCurrent bid: %s\nMin next bid: %s\nAuction ends: %s\n\n%s\n\n(Added to your watchlist)' \
  "$TITLE" "$CONDITION" "$VALUE" "$CURRENT_BID" "$MIN_NEXT_BID" "$ENDS_ON" "$LOT_URL")

curl -s --max-time 15 -X POST "https://api.telegram.org/bot${BOT_TOKEN}/sendMessage" \
  -H "Content-Type: application/json" \
  -d "$(python3 -c "import json,sys; print(json.dumps({'chat_id': '$CHAT_ID', 'text': sys.argv[1], 'disable_web_page_preview': False}))" "$MESSAGE")" \
  -o /dev/null

echo "$MESSAGE"
