#!/bin/bash
# Maxx.ca product scanner — searches for configured items, adds to watchlist, and alerts via Telegram.
# Add new watch targets by appending to the WATCHES array below.
# Runs on a schedule via OpenClaw cron. Tracks seen lots to avoid duplicate alerts.

set -euo pipefail

VAULT_KEY=$(cat ~/.vault_key)
STATE_FILE="/home/user/.openclaw/workspace/scripts/maxx_scanner_seen.txt"
BOT_TOKEN=$(grep TELEGRAM_BOT_TOKEN ~/.openclaw/.env | cut -d= -f2)
CHAT_ID="<TELEGRAM_CHAT_ID>"
BASE_URL="https://www.maxx.ca"

# ── Watch targets ─────────────────────────────────────────────────────────────
# Format: "SEARCH_QUERY|TITLE_FILTER_REGEX|ALERT_LABEL"
# SEARCH_QUERY:      term sent to Maxx search
# TITLE_FILTER_REGEX: perl regex applied to result titles (case-insensitive)
# ALERT_LABEL:       friendly name used in Telegram message
WATCHES=(
  "pixel 9|pixel\s+9\b|Google Pixel 9+"
  "pixel 10|pixel\s+10\b|Google Pixel 9+"
  "pixel 11|pixel\s+11\b|Google Pixel 9+"
  "pixel 12|pixel\s+12\b|Google Pixel 9+"
  "snore pillow|snor|Snore Pillow"
  "health|^(?!.*(mattress|beautyrest|beauty\s*rest)).*health|Health & Beauty"
  "beauty|^(?!.*(mattress|beautyrest|beauty\s*rest)).*beauty|Health & Beauty"
  "blinds|\bblinds?\b|Window Blinds"
  "wall tile|wall\s+tile|Wall Tiles"
  "hexclad|hexclad|HexClad"
  "pixel buds pro|pixel\s+buds\s+pro\s*3|Google Pixel Buds Pro 3"
  "m.2 ssd|m\.?2\s+ssd|M.2 SSD"
  "nvme|nvme|NVMe SSD"
  "ssd|^(?!.*(laptop|notebook|chromebook|desktop|\bpc\b|computer|portable|external|enclosure|adapter|case|dock)).*\b(ssd|solid\s+state)\b|Internal SSD"
  "3d printer filament|^(?=.*filament)(?=.*\b(pla|pet-?g|abs)\b)|3D Printer Filament"
  "dual compartment trash can|dual.?compartment|Dual-Compartment Trash\/Recycling Can"
  "recycling garbage can|recycl\w*.{0,10}garbage|Dual-Compartment Trash\/Recycling Can"
  "recycling trash can|recycl\w*.{0,10}trash|Dual-Compartment Trash\/Recycling Can"
  "garbage recycling can|garbage.{0,10}recycl\w*|Dual-Compartment Trash\/Recycling Can"
  "trash recycling can|trash.{0,10}recycl\w*|Dual-Compartment Trash\/Recycling Can"
  "double bin trash|double\s+bin|Dual-Compartment Trash\/Recycling Can"
  "smart switch|smart.{0,20}(switch|dimmer|plug|outlet)|Smart Light Controls"
  "smart plug|smart.{0,20}(plug|outlet)|Smart Light Controls"
  "dimmer|smart.{0,20}dimmer|caseta|(wi-?fi|zigbee|z-?wave|matter).{0,20}dimmer|Smart Light Controls"
  "light switch|(smart|wi-?fi|zigbee|z-?wave|matter).{0,25}(light\s+)?(switch|dimmer)|Smart Light Controls"
  "lutron|caseta|lutron.{0,30}smart|Smart Light Controls"
  "kasa|kasa.{0,40}(switch|dimmer|plug|outlet)|Smart Light Controls"
  "shelly|shelly|Smart Light Controls"
  "leviton|leviton.{0,30}smart|decora smart|Smart Light Controls"
  "philips hue|hue.{0,30}(dimmer|switch|bridge|hub)|Smart Light Controls"
  "pull out cabinet|pull.?out.{0,25}(cabinet|organi[sz]er|shel(f|ves)|drawer|basket|trash|waste|garbage)|Pull-Out Cabinet Organizers"
  "slide out cabinet|slide.?out.{0,25}(cabinet|organi[sz]er|shel(f|ves)|drawer|basket)|Pull-Out Cabinet Organizers"
  "rev-a-shelf|rev.?a.?shelf|Pull-Out Cabinet Organizers"
  "under sink organizer|under.?(sink|cabinet).{0,25}(organi[sz]er|pull|slid|caddy|basket)|Pull-Out Cabinet Organizers"
  "sliding basket|(slid(e|ing)|roll.?out).{0,20}(basket|shel(f|ves)|drawer).{0,20}(cabinet|pantry|kitchen)|Pull-Out Cabinet Organizers"
  "waste container pullout|waste.{0,15}container.{0,20}(pull|slid)|Pull-Out Cabinet Organizers"
  "shower caddy|shower.{0,10}(caddy|caddies|organi[sz]er|shel(f|ves)|rack|basket)|Shower Caddies"
  "shower caddies|shower.{0,10}(caddy|caddies)|Shower Caddies"
  "robot vacuum|^(?!.*(replacement|accessor|spare|parts\b|filters?\b|brush(es)?\b|mop\s+pads?|dust\s+bags?|bags?\s+for|for\s+(irobot|roomba|roborock|eufy|shark|ecovacs))).*(robot(ic)?.{0,15}(vacuum|vac|mop|cleaner)|roomba|roborock|robovac|deebot|braava)|Robot Vacuum"
  "roomba|^(?!.*(replacement|accessor|spare|parts\b|filters?\b|brush(es)?\b|mop\s+pads?|dust\s+bags?|bags?\s+for|for\s+(irobot|roomba|roborock|eufy|shark|ecovacs))).*(robot(ic)?.{0,15}(vacuum|vac|mop|cleaner)|roomba|roborock|robovac|deebot|braava)|Robot Vacuum"
  "roborock|^(?!.*(replacement|accessor|spare|parts\b|filters?\b|brush(es)?\b|mop\s+pads?|dust\s+bags?|bags?\s+for|for\s+(irobot|roomba|roborock|eufy|shark|ecovacs))).*(robot(ic)?.{0,15}(vacuum|vac|mop|cleaner)|roomba|roborock|robovac|deebot|braava)|Robot Vacuum"
  "robovac|^(?!.*(replacement|accessor|spare|parts\b|filters?\b|brush(es)?\b|mop\s+pads?|dust\s+bags?|bags?\s+for|for\s+(irobot|roomba|roborock|eufy|shark|ecovacs))).*(robot(ic)?.{0,15}(vacuum|vac|mop|cleaner)|roomba|roborock|robovac|deebot|braava)|Robot Vacuum"
  "deebot|^(?!.*(replacement|accessor|spare|parts\b|filters?\b|brush(es)?\b|mop\s+pads?|dust\s+bags?|bags?\s+for|for\s+(irobot|roomba|roborock|eufy|shark|ecovacs))).*(robot(ic)?.{0,15}(vacuum|vac|mop|cleaner)|roomba|roborock|robovac|deebot|braava)|Robot Vacuum"
  "dreame|^(?!.*(replacement|accessor|spare|parts\b|filters?\b|brush(es)?\b|mop\s+pads?|dust\s+bags?|bags?\s+for|for\s+dreame|hair|dryer)).*dreame.{0,60}(vacuum|\bvac\b|mop|robot|cleaner|\b(bot\s*)?[ldxzhrt]\d)|Dreame Vacuum"
  "litter box|^(?!.*(\bmat\b|scoop|liner|filter|deodori[sz]er|replacement|accessor|parts\b)).*(automatic|self[- ]?clean\w*|auto[- ]?clean\w*|smart|robot\w*|electric).{0,40}litter|Automatic Cat Litter Box"
  "litter robot|litter.?robot|whisker.{0,20}litter|petsafe.{0,30}scoop|Automatic Cat Litter Box"
)
# ─────────────────────────────────────────────────────────────────────────────

touch "$STATE_FILE"

# Read Maxx credentials from vault
MAXX_EMAIL=$(openssl enc -d -aes-256-cbc -pbkdf2 -in ~/.credentials.vault -pass pass:"$VAULT_KEY" 2>/dev/null \
  | python3 -c "import json,sys; d=json.load(sys.stdin); print(d['maxx']['email'])")
MAXX_PASS=$(openssl enc -d -aes-256-cbc -pbkdf2 -in ~/.credentials.vault -pass pass:"$VAULT_KEY" 2>/dev/null \
  | python3 -c "import json,sys; d=json.load(sys.stdin); print(d['maxx']['password'])")

PW_DIR="/home/user/playwright"
PW_FETCH="$PW_DIR/maxx_search_fetch.js"
export MAXX_EMAIL MAXX_PASS

# Send to Telegram via python (safe JSON, splits >3800 chars); returns non-zero unless every chunk is accepted
tg_send() {
  TG_TEXT="$(echo -e "$1")" BOT_TOKEN="$BOT_TOKEN" CHAT_ID="$CHAT_ID" python3 - <<'TGEOF'
import json, os, sys, urllib.request
text, chunks, cur = os.environ["TG_TEXT"], [], ""
for block in text.split("\n\n"):
    if len(cur) + len(block) + 2 > 3800 and cur:
        chunks.append(cur); cur = ""
    cur += block + "\n\n"
if cur.strip(): chunks.append(cur)
for c in chunks:
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{os.environ['BOT_TOKEN']}/sendMessage",
        data=json.dumps({"chat_id": os.environ["CHAT_ID"], "text": c.strip(), "disable_web_page_preview": True}).encode(),
        headers={"Content-Type": "application/json"})
    try:
        if not json.load(urllib.request.urlopen(req, timeout=15)).get("ok"): sys.exit(1)
    except Exception:
        sys.exit(1)
TGEOF
}

NEW_LOTS=""
RESULTS_DIR=$(mktemp -d /tmp/maxx_scanner_results.XXXXXX)
HTML_DIR=$(mktemp -d /tmp/maxx_scanner_html.XXXXXX)
PY_SCRIPT=$(mktemp /tmp/maxx_scanner_parser.XXXXXX.py)

cat > "$PY_SCRIPT" <<'PYEOF'
import re, sys, html as html_lib
html = sys.stdin.read()
# Split into per-listing blocks, extract lot ID, listing ID, and title from each
blocks = re.split(r'(?=data-listingid=")', html)
seen = set()
for block in blocks:
    lid_m = re.match(r'data-listingid="(\d+)"', block)
    if not lid_m:
        continue
    listing_id = lid_m.group(1)
    # Auction lots link to /Event/LotDetails/<lot>; fixed-price "Buy Now" deals link to /Listing/Details/<listing>
    lot_m = re.search(r'href="(/(?:Event/LotDetails|Listing/Details)/(\d+))/', block)
    title_m = re.search(r'class="listing-link"[^>]*title="([^"]+)"', block)
    if lot_m and title_m:
        path, lot_id = lot_m.group(1), lot_m.group(2)
        title = html_lib.unescape(title_m.group(1)).replace("|", "/")
        if lot_id not in seen:
            seen.add(lot_id)
            print(f"{lot_id}|{listing_id}|{title}|{path}")
PYEOF

# Fetch all searches through a stealth browser (Cloudflare 403s plain curl since Oct 2026)
QUERIES=()
for WATCH in "${WATCHES[@]}"; do QUERIES+=("${WATCH%%|*}"); done
PW_RC=0
(cd "$PW_DIR" && env -u HTTP_PROXY -u HTTPS_PROXY -u http_proxy -u https_proxy -u ALL_PROXY node "$PW_FETCH" search "$HTML_DIR" "${QUERIES[@]}") 2>/tmp/maxx_scanner_pw.err || PW_RC=$?
FETCHED=$(find "$HTML_DIR" -name '*.html' | wc -l)
LISTINGS=$(cat "$HTML_DIR"/*.html 2>/dev/null | grep -c 'data-listingid=' || true)
if [[ $PW_RC -ne 0 || $FETCHED -eq 0 || $LISTINGS -eq 0 ]]; then
  echo "$(date): SCAN FAILED rc=$PW_RC fetched=$FETCHED listings=$LISTINGS $(head -c 300 /tmp/maxx_scanner_pw.err)" >> /tmp/maxx_scanner.log
  tg_send "⚠️ Maxx scanner FAILED: searches blocked or empty (rc=$PW_RC, pages=$FETCHED, listings=$LISTINGS). No lots checked this run."
  rm -rf "$RESULTS_DIR" "$HTML_DIR" "$PY_SCRIPT"
  exit 1
fi

IDX=0
for WATCH in "${WATCHES[@]}"; do
  LABEL="${WATCH##*|}"
  FILTER="${WATCH#*|}"; FILTER="${FILTER%|*}"
  HTML_FILE="$HTML_DIR/$IDX.html"
  OUT="$RESULTS_DIR/$IDX"
  if [[ -f "$HTML_FILE" ]]; then
    python3 "$PY_SCRIPT" < "$HTML_FILE" | while IFS='|' read -r LOT_ID LISTING_ID TITLE LOT_PATH; do
      [[ -z "$LOT_ID" || -z "$LISTING_ID" || -z "$TITLE" ]] && continue
      echo "$TITLE" | grep -qiP "$FILTER" || continue
      printf '%s|%s|%s|%s|%s\n' "$LOT_ID" "$LISTING_ID" "$TITLE" "$LABEL" "$LOT_PATH" >> "$OUT"
    done
  fi
  IDX=$((IDX + 1))
done

# Searches that failed individually (blocked/timeout) — reported, never silently skipped
FAILED_QUERIES=$(grep -oP '^FAILED: \K[^:]+' /tmp/maxx_scanner_pw.err | paste -sd ', ' || true)

# Process results (sequential: state file), collect listings to watch
WATCH_IDS=()
NEW_IDS=()
for RESULT_FILE in "$RESULTS_DIR"/*; do
  [[ -f "$RESULT_FILE" ]] || continue
  while IFS='|' read -r LOT_ID LISTING_ID TITLE LABEL LOT_PATH; do
    [[ -z "$LOT_ID" ]] && continue
    grep -qx "$LOT_ID" "$STATE_FILE" && continue
    printf '%s\n' "${NEW_IDS[@]}" | grep -qx "$LOT_ID" && continue
    NEW_IDS+=("$LOT_ID")
    WATCH_IDS+=("$LISTING_ID")
    NEW_LOTS="${NEW_LOTS}[${LABEL}] ${TITLE}\n$BASE_URL$LOT_PATH\n\n"
  done < "$RESULT_FILE"
done

rm -f "$PY_SCRIPT"
[[ -n "${MAXX_KEEP_HTML:-}" ]] && cp -r "$HTML_DIR" /tmp/maxx_last_html; rm -rf "$RESULTS_DIR" "$HTML_DIR"

if [[ -n "$NEW_LOTS" ]]; then
  # Only mark lots as seen once Telegram confirms delivery, so a failed send re-alerts next run
  if tg_send "New Maxx.ca listing(s) on your watchlist:\n\n${NEW_LOTS}"; then
    printf '%s\n' "${NEW_IDS[@]}" >> "$STATE_FILE"
    WATCH_OUT=$(cd "$PW_DIR" && env -u HTTP_PROXY -u HTTPS_PROXY -u http_proxy -u https_proxy -u ALL_PROXY node "$PW_FETCH" watch "${WATCH_IDS[@]}" 2>&1 || true)
    WATCH_OK=$(echo "$WATCH_OUT" | grep -cE ': (added|already)$' || true)
    echo "$(date): ${#NEW_IDS[@]} new lot(s) alerted; watchlist adds ok=$WATCH_OK/${#WATCH_IDS[@]}" >> /tmp/maxx_scanner.log
  else
    echo "$(date): TELEGRAM SEND FAILED for ${#NEW_IDS[@]} new lot(s); not marked seen, will retry next run" >> /tmp/maxx_scanner.log
  fi
else
  echo "$(date): No new listings found (searched $FETCHED/${#QUERIES[@]} queries, $LISTINGS listing refs)." >> /tmp/maxx_scanner.log
fi

if [[ -n "$FAILED_QUERIES" ]]; then
  echo "$(date): PARTIAL FAILURE: $FAILED_QUERIES" >> /tmp/maxx_scanner.log
  tg_send "⚠️ Maxx scanner: these searches failed this run and were not checked: $FAILED_QUERIES" || true
fi
tail -2 /tmp/maxx_scanner.log
