#!/usr/bin/env node
for (const k of ["HTTP_PROXY","HTTPS_PROXY","http_proxy","https_proxy","ALL_PROXY","all_proxy"]) delete process.env[k]; // proxyfix: local proxy breaks browsers
/**
 * Gmail monitor for Booking.com CANCELLATION emails.
 * Reverse of booking_gmail_monitor.js:
 *   - Detect cancellation emails ("Canceled booking!" from noreply@booking.com)
 *   - Pull res_id from the email
 *   - Look up check-in/checkout (from cached new-reservation state if available,
 *     otherwise scrape the Extranet cancelled reservation page)
 *   - Unblock the two dates that were previously blocked (day-before-checkin + checkout)
 *   - Remove the August PIN tied to the guest's phone if one was loaded
 *   - Remove any pending 72h cron job tied to that res_id
 *
 * Runs alongside the new-reservation monitor on the same Gmail/OAuth setup.
 */

const { google } = require('googleapis');
const { execSync, spawnSync } = require('child_process');
const fs = require('fs');
const path = require('path');
const https = require('https');

const AUGUST_PIN_SCRIPT = '/home/user/.openclaw/workspace/scripts/august_booking_pin.py';
const UNBLOCK_SCRIPT = path.join(__dirname, 'booking_unblock_dates.js');
const DASHBOARD_COLLECT_SCRIPT = '/home/user/.openclaw/workspace/bookings-dashboard/collect.py';
const CANCELLED_IDS_FILE = '/home/user/.booking_cancelled_ids.json';

function refreshDashboard() {
  const result = spawnSync('python3', [DASHBOARD_COLLECT_SCRIPT], { encoding: 'utf8', timeout: 60000 });
  if (result.status !== 0) {
    console.error('Dashboard refresh failed:', result.stderr || result.error);
  } else {
    console.log('Dashboard refreshed.');
  }
}

// collect.py only hides a Booking.com reservation once its resId lands here.
// Without this, a same-day cancellation stays on the dashboard until the next
// 9am extranet scrape happens to see it as cancelled too.
function markCancelledForDashboard(resId) {
  let data = { cancelled: [] };
  try {
    data = JSON.parse(fs.readFileSync(CANCELLED_IDS_FILE, 'utf8'));
  } catch { /* file may not exist yet */ }
  const known = new Set(data.cancelled || []);
  if (!known.has(resId)) {
    known.add(resId);
    fs.writeFileSync(CANCELLED_IDS_FILE, JSON.stringify({
      updatedAt: new Date().toISOString(),
      cancelled: Array.from(known).sort(),
    }, null, 2));
    fs.chmodSync(CANCELLED_IDS_FILE, 0o600);
  }
}

const etTimestamp = () => new Date().toLocaleString('en-CA', {
  timeZone: 'America/Toronto', hour12: false,
  year: 'numeric', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit', second: '2-digit',
}).replace(',', '') + ' ET';

const STATE_FILE = '/home/user/.booking_gmail_cancel_state.json';
const RES_CACHE_FILE = '/home/user/.booking_reservation_cache.json';
const CREDS_FILE = '/home/user/.google_oauth_credentials.json';
const TOKEN_FILE = '/home/user/.google_oauth_token.json';
const TELEGRAM_CHAT_ID = '<TELEGRAM_CHAT_ID>';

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

// ── OAuth (shared with new-reservation monitor) ───────────────────────────────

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

// ── state ─────────────────────────────────────────────────────────────────────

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

// ── res_id parsing ────────────────────────────────────────────────────────────

function parseResId(emailBody, subject) {
  // Subject like: "Booking.com - Canceled booking! (1234567890, Saturday, October 17, 2026)"
  const subjMatch = subject?.match(/\((\d{6,})/);
  if (subjMatch) return subjMatch[1];
  const m = emailBody.match(/res_id=(\d+)/);
  return m ? m[1] : null;
}

// ── fetch cancelled reservation details from Extranet (fallback) ──────────────

async function fetchCancelledReservationDetails(resId) {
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

// ── cron cleanup ──────────────────────────────────────────────────────────────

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

// ── PIN removal ───────────────────────────────────────────────────────────────

function tryRemoveAugustPin({ phone, pin, checkin }) {
  if (!phone && !pin) return { status: 'skipped', reason: 'no phone or pin to match' };
  const payload = {};
  if (phone) payload.phone = phone;
  if (pin) payload.pin = pin;
  if (checkin) payload.checkin = `${checkin}T18:00:00.000Z`;
  const r = spawnSync('python3', [AUGUST_PIN_SCRIPT, '--remove', JSON.stringify(payload)], { timeout: 30000, encoding: 'utf8' });
  if (r.status !== 0) {
    console.log(`  August PIN remove error: ${r.stderr}`);
    return { status: 'error', stderr: r.stderr };
  }
  try { return JSON.parse(r.stdout); } catch { return { status: 'error', stdout: r.stdout }; }
}

// ── main monitor ──────────────────────────────────────────────────────────────

async function monitor() {
  const auth = await authorize();
  const gmail = google.gmail({ version: 'v1', auth });
  const state = loadState();
  const resCache = loadResCache();

  console.log(`[${etTimestamp()}] Checking Gmail for new Booking.com cancellation emails...`);

  const afterSeconds = Math.floor(new Date(state.lastCheck).getTime() / 1000);
  const res = await gmail.users.messages.list({
    userId: 'me',
    q: `from:noreply@booking.com subject:"Canceled booking" after:${afterSeconds}`,
    maxResults: 20,
  });
  const messages = res.data.messages || [];
  console.log(`Found ${messages.length} cancellation message(s).`);

  const cancellations = [];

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
      console.log('  Could not find res_id in cancellation email.');
      state.processedIds.push(msg.id);
      continue;
    }

    // Prefer cached details from new-reservation monitor (avoids extra login & 404s
    // on already-removed reservations).
    let details = resCache[resId] || null;
    if (!details || !details.checkin || !details.checkout) {
      console.log(`  No cache for res #${resId}; scraping Extranet...`);
      details = await fetchCancelledReservationDetails(resId).catch(err => {
        console.log(`  Extranet scrape failed: ${err.message}`);
        return null;
      });
    }

    if (!details || !details.checkin || !details.checkout) {
      sendTelegram(`⚠️ Booking.com cancellation #${resId} detected but check-in/checkout could not be resolved. Unblock dates manually.`);
      state.processedIds.push(msg.id);
      continue;
    }

    cancellations.push({ ...details, resId, subject, msgId: msg.id });
    state.processedIds.push(msg.id);
    if (state.processedIds.length > 200) state.processedIds = state.processedIds.slice(-200);
  }

  state.lastCheck = new Date().toISOString();
  saveState(state);

  for (const c of cancellations) {
    console.log(`Cancellation #${c.resId}: unblocking ${c.checkin} → ${c.checkout}`);
    markCancelledForDashboard(c.resId);
    const unblock = spawnSync('node', [UNBLOCK_SCRIPT, c.checkin, c.checkout], { stdio: 'inherit', timeout: 180000 });
    const unblocked = unblock.status === 0;

    let pinStatus = '';
    if (c.phone || c.pin) {
      const pinResult = tryRemoveAugustPin({ phone: c.phone, pin: c.pin, checkin: c.checkin });
      if (pinResult.status === 'ok') {
        const last4 = pinResult.pin;
        pinStatus = `\n🔑 August PIN *${last4}* removed.`;
      } else if (pinResult.status === 'not_found') {
        pinStatus = `\nℹ️ No matching August PIN to remove.`;
      } else {
        pinStatus = `\n⚠️ August PIN removal failed (${pinResult.reason || pinResult.status}). Check lock manually.`;
      }
    } else {
      pinStatus = `\nℹ️ No phone/PIN tied to this booking — nothing to remove on the lock.`;
    }

    const cronRemoved = removePending72hCron(c.resId);
    const cronNote = cronRemoved ? `\n🧹 Pending 72h PIN cron cleared.` : '';

    const day = (s) => s; // dates already ISO
    const dayBefore = (() => {
      const d = new Date(c.checkin + 'T12:00:00'); d.setDate(d.getDate() - 1);
      return d.toISOString().slice(0, 10);
    })();

    if (unblocked) {
      sendTelegram(
        `🚫 Booking.com CANCELLATION #${c.resId}\n\nGuest: ${c.guestName}\nWas: ${c.checkin} → ${c.checkout}\nAuto-unblocked: ${dayBefore} (day before) and ${c.checkout} (checkout day).${pinStatus}${cronNote}`
      );
    } else {
      sendTelegram(
        `⚠️ Booking.com CANCELLATION #${c.resId} — date UN-blocking FAILED.\n\nGuest: ${c.guestName}\nWas: ${c.checkin} → ${c.checkout}\nPlease unblock manually: ${dayBefore} and ${c.checkout}.${pinStatus}${cronNote}`
      );
    }
  }

  if (cancellations.length === 0) {
    console.log('No new cancellations.');
  } else {
    refreshDashboard();
  }
}

if (require.main === module) {
  monitor().catch(err => {
    console.error('Cancellation monitor error:', err.message);
    sendTelegram(`⚠️ Booking.com cancellation monitor error: ${err.message}`);
    process.exit(1);
  });
}
