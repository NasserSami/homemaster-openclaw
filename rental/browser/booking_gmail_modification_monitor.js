#!/usr/bin/env node
for (const k of ["HTTP_PROXY","HTTPS_PROXY","http_proxy","https_proxy","ALL_PROXY","all_proxy"]) delete process.env[k]; // proxyfix: local proxy breaks browsers
/**
 * Gmail monitor for Booking.com MODIFICATION emails.
 * Companion to booking_gmail_monitor.js (new) and booking_gmail_cancellation_monitor.js (cancel):
 *   - Detect modification emails ("Modified booking!" from noreply@booking.com)
 *   - Pull res_id from the subject
 *   - Old dates come from the reservation cache (what's currently blocked)
 *   - New dates are scraped live from the Extranet (the email itself never states them)
 *   - Unblock the old day-before-checkin + checkout, block the new ones
 *   - Update the reservation cache with the new dates
 *   - If check-in moved, remove/replace the August PIN (or its pending 72h schedule)
 *
 * Runs alongside the new-reservation and cancellation monitors on the same cron cadence.
 */

const { google } = require('googleapis');
const { execSync, spawnSync } = require('child_process');
const fs = require('fs');
const path = require('path');
const https = require('https');

const AUGUST_PIN_SCRIPT = '/home/user/.openclaw/workspace/scripts/august_booking_pin.py';
const PIN_72H_SCRIPT = path.join(__dirname, 'booking_pin_72h_check.js');
const BLOCK_SCRIPT = path.join(__dirname, 'booking_block_dates.js');
const UNBLOCK_SCRIPT = path.join(__dirname, 'booking_unblock_dates.js');
const DASHBOARD_COLLECT_SCRIPT = '/home/user/.openclaw/workspace/bookings-dashboard/collect.py';

const STATE_FILE = '/home/user/.booking_gmail_modification_state.json';
const RES_CACHE_FILE = '/home/user/.booking_reservation_cache.json';
const CREDS_FILE = '/home/user/.google_oauth_credentials.json';
const TOKEN_FILE = '/home/user/.google_oauth_token.json';
const TELEGRAM_CHAT_ID = '<TELEGRAM_CHAT_ID>';

function refreshDashboard() {
  const result = spawnSync('python3', [DASHBOARD_COLLECT_SCRIPT], { encoding: 'utf8', timeout: 60000 });
  if (result.status !== 0) {
    console.error('Dashboard refresh failed:', result.stderr || result.error);
  } else {
    console.log('Dashboard refreshed.');
  }
}

const etTimestamp = () => new Date().toLocaleString('en-CA', {
  timeZone: 'America/Toronto', hour12: false,
  year: 'numeric', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit', second: '2-digit',
}).replace(',', '') + ' ET';

// ── telegram helper ───────────────────────────────────────────────────────────

function getTelegramToken() {
  try {
    const env = fs.readFileSync('/home/user/.openclaw/.env', 'utf8');
    const m = env.match(/TELEGRAM_BOT_TOKEN=(.+)/);
    return m ? m[1].trim() : null;
  } catch { return null; }
}

function sendTelegram(text) {
  const token = getTelegramToken();
  if (!token) return;
  const body = JSON.stringify({ chat_id: TELEGRAM_CHAT_ID, text });
  const req = https.request({
    hostname: 'api.telegram.org',
    path: `/bot${token}/sendMessage`,
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(body) },
  }, () => {});
  req.on('error', () => {});
  req.write(body);
  req.end();
}

// ── OAuth (shared with the other monitors) ────────────────────────────────────

async function authorize() {
  if (!fs.existsSync(CREDS_FILE) || !fs.existsSync(TOKEN_FILE)) {
    throw new Error('OAuth not set up. Run: node booking_gmail_monitor.js --setup');
  }
  const { client_id, client_secret, redirect_uri } = JSON.parse(fs.readFileSync(CREDS_FILE, 'utf8'));
  const oAuth2Client = new google.auth.OAuth2(client_id, client_secret, redirect_uri || 'http://localhost:9876');
  const token = JSON.parse(fs.readFileSync(TOKEN_FILE, 'utf8'));
  oAuth2Client.setCredentials(token);
  if (token.expiry_date && token.expiry_date < Date.now()) {
    const { credentials } = await oAuth2Client.refreshAccessToken();
    fs.writeFileSync(TOKEN_FILE, JSON.stringify(credentials, null, 2));
    oAuth2Client.setCredentials(credentials);
  }
  return oAuth2Client;
}

// ── state / cache ──────────────────────────────────────────────────────────────

function loadState() {
  if (fs.existsSync(STATE_FILE)) return JSON.parse(fs.readFileSync(STATE_FILE, 'utf8'));
  return { processedIds: [], lastCheck: new Date(Date.now() - 24 * 3600 * 1000).toISOString() };
}

function saveState(state) {
  fs.writeFileSync(STATE_FILE, JSON.stringify(state, null, 2));
  fs.chmodSync(STATE_FILE, 0o600);
}

function loadResCache() {
  if (fs.existsSync(RES_CACHE_FILE)) {
    try { return JSON.parse(fs.readFileSync(RES_CACHE_FILE, 'utf8')); } catch { return {}; }
  }
  return {};
}

function cacheReservation(resId, details) {
  const cache = loadResCache();
  cache[resId] = {
    checkin: details.checkin,
    checkout: details.checkout,
    guestName: details.guestName,
    phone: details.phone,
    cachedAt: new Date().toISOString(),
  };
  fs.writeFileSync(RES_CACHE_FILE, JSON.stringify(cache, null, 2));
  fs.chmodSync(RES_CACHE_FILE, 0o600);
}

// collect.py trusts the live reservation-table feed (~/.bookings_raw.json or
// ~/.booking_res_status.json, whichever has the newer generatedAt) over the
// append-only cache above. Both are only refreshed by the 9am scrape or a
// manual booking_res_status.js run, so without this a modification stays
// correct in the cache but silently reverts to the pre-modification dates on
// the dashboard until the next morning's scrape happens to overwrite it.
const LIVE_FEED_FILES = [
  '/home/user/.bookings_raw.json',
  '/home/user/.booking_res_status.json',
];

function patchLiveFeeds(resId, details) {
  for (const file of LIVE_FEED_FILES) {
    if (!fs.existsSync(file)) continue;
    try {
      const data = JSON.parse(fs.readFileSync(file, 'utf8'));
      let changed = false;
      for (const r of data.reservations || []) {
        if (r.resId === resId) {
          r.checkin = details.checkin;
          r.checkout = details.checkout;
          if (details.guestName) r.guest = details.guestName;
          changed = true;
        }
      }
      if (changed) {
        fs.writeFileSync(file, JSON.stringify(data, null, 2));
        console.log(`  Patched live feed entry for res #${resId} in ${file}`);
      }
    } catch (e) {
      console.log(`  Could not patch ${file}: ${e.message}`);
    }
  }
}

// ── res_id parsing ────────────────────────────────────────────────────────────

function parseResId(emailBody, subject) {
  // Subject like: "Booking.com - Modified booking! (1234567890, Thursday, September 3, 2026)"
  const subjMatch = subject?.match(/\((\d{6,})/);
  if (subjMatch) return subjMatch[1];
  const m = emailBody.match(/res_id=(\d+)/);
  return m ? m[1] : null;
}

// ── fetch current (post-modification) reservation details from Extranet ───────

async function fetchCurrentReservationDetails(resId) {
  const { chromium } = require('playwright');
  const creds = JSON.parse(
    execSync(`openssl enc -aes-256-cbc -d -pbkdf2 -in /home/user/.credentials.vault -pass file:/home/user/.vault_key`).toString()
  );

  const browser = await chromium.launch({ headless: true, args: ['--no-sandbox', '--disable-blink-features=AutomationControlled'] });
  const ctx = await browser.newContext({
    userAgent: 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36',
    viewport: { width: 1280, height: 900 }, locale: 'en-CA', timezoneId: 'America/Toronto',
  });
  await ctx.addInitScript(() => {
    Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
    window.chrome = { runtime: {} };
  });
  const page = await ctx.newPage();
  try {
    await page.goto('https://admin.booking.com/', { waitUntil: 'domcontentloaded', timeout: 30000 });
    await page.waitForTimeout(3000);
    const u = await page.waitForSelector('input[name="loginname"]', { timeout: 15000, state: 'visible' });
    await u.fill(creds.booking_com.email);
    await page.keyboard.press('Enter');
    await page.waitForURL('**/password**', { timeout: 12000 });
    const pw = await page.waitForSelector('input[type="password"]', { timeout: 10000, state: 'visible' });
    await pw.fill(creds.booking_com.password);
    await page.keyboard.press('Enter');
    await page.waitForURL('**admin.booking.com/hotel**', { timeout: 15000 });
    await page.waitForTimeout(2000);
    const ses = page.url().match(/ses=([^&]+)/)[1];

    const resUrl = `https://admin.booking.com/hotel/hoteladmin/extranet_ng/manage/booking.html?res_id=${resId}&hotel_id=${process.env.BOOKING_HOTEL_ID}&lang=en-us&ses=${ses}`;
    await page.goto(resUrl, { waitUntil: 'networkidle', timeout: 30000 }).catch(() => {});
    await page.waitForTimeout(3000);
    const text = await page.evaluate(() => document.body.innerText);

    const checkinMatch = text.match(/check.in[:\s]+(?:\w+,?\s+)?(\w+\s+\d{1,2},?\s+\d{4}|\d{1,2}\s+\w+\s+\d{4})/i);
    const checkoutMatch = text.match(/check.out[:\s]+(?:\w+,?\s+)?(\w+\s+\d{1,2},?\s+\d{4}|\d{1,2}\s+\w+\s+\d{4})/i);
    if (!checkinMatch || !checkoutMatch) return null;
    const normalize = (str) => {
      const d = new Date(str);
      return isNaN(d.getTime()) ? null : d.toISOString().slice(0, 10);
    };
    let guestName = 'Guest Booking';
    const nameMatch = text.match(/(?:booker|guest name|booked by|guest)[:\s]+([A-Z][a-zA-Z'-]+(?: [A-Z][a-zA-Z'-]+)+)/);
    if (nameMatch) guestName = nameMatch[1].trim();
    let phone = null;
    const phonePatterns = [
      /(?:phone|mobile|telephone|contact number)[:\s#*]+([+0-9()\s.\-]{7,20})/i,
      /(\+1[\s\-.]?\(?\d{3}\)?[\s\-.]?\d{3}[\s\-.]?\d{4})/,
      /(\(\d{3}\)[\s\-.]?\d{3}[\s\-.]?\d{4})/,
    ];
    for (const pat of phonePatterns) {
      const m = text.match(pat);
      if (m) { const d = m[1].replace(/\D/g, ''); if (d.length >= 10) { phone = d; break; } }
    }
    return { checkin: normalize(checkinMatch[1]), checkout: normalize(checkoutMatch[1]), guestName, phone };
  } finally {
    await browser.close();
  }
}

// ── cron cleanup / scheduling ───────────────────────────────────────────────────

function removePending72hCron(resId) {
  try {
    const current = execSync('crontab -l 2>/dev/null || true').toString();
    if (!current.includes(`# booking-pin-${resId}`)) return false;
    const updated = current
      .split('\n')
      .filter(line => !line.includes(`# booking-pin-${resId}`))
      .join('\n');
    execSync(`echo ${JSON.stringify(updated)} | crontab -`);
    console.log(`  Removed pending 72h cron entry for res #${resId}.`);
    return true;
  } catch (e) {
    console.log(`  Failed to remove cron for res #${resId}: ${e.message}`);
    return false;
  }
}

function schedule72hPinCheck(resId, checkin, checkout, guestName) {
  const checkinDate = new Date(`${checkin}T18:00:00.000Z`); // 2pm EDT
  const triggerTime = new Date(checkinDate.getTime() - 72 * 60 * 60 * 1000);
  if (triggerTime <= new Date()) {
    console.log(`  72h trigger time already passed for res #${resId} — skipping cron schedule.`);
    return false;
  }
  const min = triggerTime.getMinutes();
  const hour = triggerTime.getHours();
  const day = triggerTime.getDate();
  const month = triggerTime.getMonth() + 1;
  const safeGuest = (guestName || 'Guest').replace(/'/g, '');
  const cmd = `node ${PIN_72H_SCRIPT} ${resId} ${checkin} ${checkout} '${safeGuest}'`;
  const entry = `${min} ${hour} ${day} ${month} * ${cmd} >> /home/user/logs/booking_pin_check.log 2>&1 # booking-pin-${resId}`;
  try {
    const current = execSync('crontab -l 2>/dev/null || true').toString();
    const updated = current.trimEnd() + '\n' + entry + '\n';
    execSync(`echo ${JSON.stringify(updated)} | crontab -`);
    console.log(`  Scheduled 72h PIN check for res #${resId} at ${triggerTime.toLocaleString('en-CA', { timeZone: 'America/Toronto' })} ET`);
    return true;
  } catch (e) {
    console.log(`  Failed to schedule cron for res #${resId}: ${e.message}`);
    return false;
  }
}

// ── PIN transition (old checkin → new checkin) ─────────────────────────────────

function tryRemoveAugustPin({ phone, checkin }) {
  if (!phone) return { status: 'skipped', reason: 'no phone to match' };
  const payload = { phone };
  if (checkin) payload.checkin = `${checkin}T18:00:00.000Z`;
  const r = spawnSync('python3', [AUGUST_PIN_SCRIPT, '--remove', JSON.stringify(payload)], { timeout: 30000, encoding: 'utf8' });
  if (r.status !== 0) return { status: 'error', stderr: r.stderr };
  try { return JSON.parse(r.stdout); } catch { return { status: 'error', stdout: r.stdout }; }
}

function tryAddAugustPin({ checkin, checkout, guestName, phone }) {
  if (!phone) return null;
  const checkinISO = new Date(`${checkin}T18:00:00.000Z`).toISOString();
  const checkoutISO = new Date(`${checkout}T16:30:00.000Z`).toISOString();
  const booking = { guest_name: guestName || 'Guest', phone, checkin: checkinISO, checkout: checkoutISO };
  const r = spawnSync('python3', [AUGUST_PIN_SCRIPT, JSON.stringify(booking)], { timeout: 30000, encoding: 'utf8' });
  if (r.status !== 0) return null;
  try { return JSON.parse(r.stdout); } catch { return null; }
}

function addDays(dateStr, days) {
  const d = new Date(dateStr + 'T12:00:00');
  d.setDate(d.getDate() + days);
  return d.toISOString().slice(0, 10);
}

// ── main monitor ──────────────────────────────────────────────────────────────

async function monitor() {
  const auth = await authorize();
  const gmail = google.gmail({ version: 'v1', auth });
  const state = loadState();

  console.log(`[${etTimestamp()}] Checking Gmail for new Booking.com modification emails...`);

  const afterSeconds = Math.floor(new Date(state.lastCheck).getTime() / 1000);
  const res = await gmail.users.messages.list({
    userId: 'me',
    q: `from:noreply@booking.com subject:"Modified booking" after:${afterSeconds}`,
    maxResults: 20,
  });
  const messages = res.data.messages || [];
  console.log(`Found ${messages.length} modification message(s).`);

  const modifications = [];

  for (const msg of messages) {
    if (state.processedIds.includes(msg.id)) continue;
    const full = await gmail.users.messages.get({ userId: 'me', id: msg.id, format: 'full' });
    const parts = full.data.payload.parts || [full.data.payload];
    let body = '';
    for (const part of parts) {
      if (part.mimeType === 'text/plain' || part.mimeType === 'text/html') {
        const data = part.body?.data;
        if (data) body += Buffer.from(data, 'base64').toString('utf8');
      }
    }
    const subject = full.data.payload.headers?.find(h => h.name === 'Subject')?.value || '';
    console.log(`Processing: ${subject}`);

    const resId = parseResId(body, subject);
    if (!resId) {
      console.log('  Could not find res_id in modification email.');
      state.processedIds.push(msg.id);
      continue;
    }

    const resCache = loadResCache();
    const oldDetails = resCache[resId] || null;

    console.log(`  Fetching current (post-modification) details for res #${resId} from Extranet...`);
    const newDetails = await fetchCurrentReservationDetails(resId).catch(err => {
      console.log(`  Extranet scrape failed: ${err.message}`);
      return null;
    });

    if (!newDetails || !newDetails.checkin || !newDetails.checkout) {
      sendTelegram(`⚠️ Booking.com modification #${resId} detected but current dates could not be resolved from the Extranet. Check/update block-out dates manually.`);
      state.processedIds.push(msg.id);
      continue;
    }

    if (!oldDetails || !oldDetails.checkin || !oldDetails.checkout) {
      console.log(`  No prior cache for res #${resId} — treating as first-seen, blocking new dates only.`);
    }

    modifications.push({ resId, subject, msgId: msg.id, oldDetails, newDetails });
    state.processedIds.push(msg.id);
    if (state.processedIds.length > 200) state.processedIds = state.processedIds.slice(-200);
  }

  state.lastCheck = new Date().toISOString();
  saveState(state);

  for (const m of modifications) {
    const { resId, oldDetails, newDetails } = m;
    const guestName = newDetails.guestName && newDetails.guestName !== 'Guest Booking'
      ? newDetails.guestName
      : (oldDetails?.guestName || newDetails.guestName);
    const phone = oldDetails?.phone || newDetails.phone;

    const checkinChanged = !oldDetails || oldDetails.checkin !== newDetails.checkin;
    const checkoutChanged = !oldDetails || oldDetails.checkout !== newDetails.checkout;

    if (!checkinChanged && !checkoutChanged) {
      console.log(`Modification #${resId}: dates unchanged (${newDetails.checkin} → ${newDetails.checkout}) — no block-out change needed.`);
      sendTelegram(`ℹ️ Booking.com modification #${resId} (${guestName}) — dates unchanged (${newDetails.checkin} → ${newDetails.checkout}). No block-out change made; review the email in case it's a non-date edit.`);
      continue;
    }

    console.log(`Modification #${resId}: ${oldDetails ? `${oldDetails.checkin} → ${oldDetails.checkout}` : '(none cached)'} ⇒ ${newDetails.checkin} → ${newDetails.checkout}`);

    let unblocked = true;
    if (oldDetails) {
      const unblock = spawnSync('node', [UNBLOCK_SCRIPT, oldDetails.checkin, oldDetails.checkout], { stdio: 'inherit', timeout: 180000 });
      unblocked = unblock.status === 0;
    }

    const block = spawnSync('node', [BLOCK_SCRIPT, newDetails.checkin, newDetails.checkout], { stdio: 'inherit', timeout: 180000 });
    const blocked = block.status === 0;

    cacheReservation(resId, { checkin: newDetails.checkin, checkout: newDetails.checkout, guestName, phone });
    patchLiveFeeds(resId, { checkin: newDetails.checkin, checkout: newDetails.checkout, guestName });

    let pinStatus = '';
    if (checkinChanged) {
      removePending72hCron(resId);
      if (phone && oldDetails) {
        tryRemoveAugustPin({ phone, checkin: oldDetails.checkin });
      }
      if (phone) {
        const pinResult = tryAddAugustPin({ checkin: newDetails.checkin, checkout: newDetails.checkout, guestName, phone });
        if (pinResult?.status === 'ok') {
          pinStatus = `\n🔑 August PIN reprogrammed for new check-in (*${pinResult.pin}*).`;
        } else {
          const scheduled = schedule72hPinCheck(resId, newDetails.checkin, newDetails.checkout, guestName);
          pinStatus = scheduled
            ? `\n⏳ August PIN reprogram failed — 72h check rescheduled for the new check-in.`
            : `\n⚠️ August PIN reprogram failed and reschedule failed — set PIN manually.`;
        }
      } else {
        const scheduled = schedule72hPinCheck(resId, newDetails.checkin, newDetails.checkout, guestName);
        pinStatus = scheduled
          ? `\n⏳ 72h PIN check rescheduled for the new check-in.`
          : `\n⚠️ Could not reschedule 72h PIN check — monitor manually.`;
      }
    }

    const oldBefore = oldDetails ? addDays(oldDetails.checkin, -1) : null;
    const newBefore = addDays(newDetails.checkin, -1);

    if (blocked && unblocked) {
      sendTelegram(
        `✏️ Booking.com MODIFICATION #${resId}\n\nGuest: ${guestName}\n` +
        (oldDetails ? `Was: ${oldDetails.checkin} → ${oldDetails.checkout}\n` : '') +
        `Now: ${newDetails.checkin} → ${newDetails.checkout}\n` +
        (oldDetails ? `Unblocked: ${oldBefore} and ${oldDetails.checkout}\n` : '') +
        `Blocked: ${newBefore} and ${newDetails.checkout}${pinStatus}`
      );
    } else {
      sendTelegram(
        `⚠️ Booking.com MODIFICATION #${resId} — block-out date update had a FAILURE (unblock ${unblocked ? 'ok' : 'FAILED'}, block ${blocked ? 'ok' : 'FAILED'}).\n\nGuest: ${guestName}\n` +
        (oldDetails ? `Was: ${oldDetails.checkin} → ${oldDetails.checkout}\n` : '') +
        `Now: ${newDetails.checkin} → ${newDetails.checkout}\nPlease check the calendar manually.${pinStatus}`
      );
    }
  }

  if (modifications.length === 0) {
    console.log('No new modifications.');
  } else {
    refreshDashboard();
  }
}

if (require.main === module) {
  monitor().catch(err => {
    console.error('Modification monitor error:', err.message);
    sendTelegram(`⚠️ Booking.com modification monitor error: ${err.message}`);
    process.exit(1);
  });
}
