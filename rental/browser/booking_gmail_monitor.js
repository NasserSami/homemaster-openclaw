#!/usr/bin/env node
for (const k of ["HTTP_PROXY","HTTPS_PROXY","http_proxy","https_proxy","ALL_PROXY","all_proxy"]) delete process.env[k]; // proxyfix: local proxy breaks browsers
/**
 * Gmail monitor for Booking.com new reservation emails.
 * Runs on a cron schedule. When a new reservation email is detected,
 * extracts check-in/checkout dates and blocks them on the Booking.com calendar.
 *
 * First-time setup: node booking_gmail_monitor.js --setup
 * Normal run:       node booking_gmail_monitor.js
 */

const { google } = require('googleapis');
const { execSync, spawnSync } = require('child_process');
const fs = require('fs');
const path = require('path');
const https = require('https');

const AUGUST_PIN_SCRIPT = '/home/user/.openclaw/workspace/scripts/august_booking_pin.py';
const PIN_72H_SCRIPT = path.join(__dirname, 'booking_pin_72h_check.js');
const DASHBOARD_COLLECT_SCRIPT = '/home/user/.openclaw/workspace/bookings-dashboard/collect.py';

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

const STATE_FILE = '/home/user/.booking_gmail_state.json';
const RES_CACHE_FILE = '/home/user/.booking_reservation_cache.json';

function cacheReservation(resId, details) {
  try {
    let cache = {};
    if (fs.existsSync(RES_CACHE_FILE)) {
      try { cache = JSON.parse(fs.readFileSync(RES_CACHE_FILE, 'utf8')); } catch {}
    }
    cache[resId] = {
      checkin: details.checkin,
      checkout: details.checkout,
      guestName: details.guestName,
      phone: details.phone,
      cachedAt: new Date().toISOString(),
    };
    fs.writeFileSync(RES_CACHE_FILE, JSON.stringify(cache, null, 2));
    fs.chmodSync(RES_CACHE_FILE, 0o600);
  } catch (e) {
    console.log(`  Failed to cache reservation: ${e.message}`);
  }
}

// collect.py's preferred path reads only feed["reservations"] and never merges in
// cache-only entries, so a brand-new reservation would stay invisible on the
// dashboard until the next 9:05am scrape without this.
const LIVE_FEED_FILES = [
  '/home/user/.bookings_raw.json',
  '/home/user/.booking_res_status.json',
];

function insertIntoLiveFeeds(resId, details) {
  for (const file of LIVE_FEED_FILES) {
    if (!fs.existsSync(file)) continue;
    try {
      const data = JSON.parse(fs.readFileSync(file, 'utf8'));
      data.reservations = data.reservations || [];
      const existing = data.reservations.find(r => r.resId === resId);
      if (existing) {
        existing.checkin = details.checkin;
        existing.checkout = details.checkout;
        if (details.guestName) existing.guest = details.guestName;
      } else {
        data.reservations.push({
          resId,
          guest: details.guestName || null,
          occupancy: null,
          checkin: details.checkin,
          checkout: details.checkout,
          status: 'ok',
          statusRaw: 'OK',
        });
      }
      fs.writeFileSync(file, JSON.stringify(data, null, 2));
      console.log(`  Inserted live feed entry for res #${resId} in ${file}`);
    } catch (e) {
      console.log(`  Could not patch ${file}: ${e.message}`);
    }
  }
}
const CREDS_FILE = '/home/user/.google_oauth_credentials.json';
const TOKEN_FILE = '/home/user/.google_oauth_token.json';
const TELEGRAM_CHAT_ID = '<TELEGRAM_CHAT_ID>';

// ── telegram helper ───────────────────────────────────────────────────────────

function getTelegramToken() {
  const env = fs.readFileSync('/home/user/.openclaw/.env', 'utf8');
  const m = env.match(/TELEGRAM_BOT_TOKEN=(.+)/);
  return m ? m[1].trim() : null;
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

// ── OAuth setup ───────────────────────────────────────────────────────────────

function getOAuthClient() {
  if (!fs.existsSync(CREDS_FILE)) {
    throw new Error(
      `OAuth credentials not found at ${CREDS_FILE}.\n` +
      'Run: node booking_gmail_monitor.js --setup\n' +
      'You will need a Google Cloud OAuth2 client_id and client_secret.'
    );
  }
  const { client_id, client_secret, redirect_uri } = JSON.parse(fs.readFileSync(CREDS_FILE, 'utf8'));
  return new google.auth.OAuth2(client_id, client_secret, redirect_uri || 'http://localhost:9876');
}

async function authorize() {
  const oAuth2Client = getOAuthClient();
  if (fs.existsSync(TOKEN_FILE)) {
    const token = JSON.parse(fs.readFileSync(TOKEN_FILE, 'utf8'));
    oAuth2Client.setCredentials(token);
    // Auto-refresh if expired
    if (token.expiry_date && token.expiry_date < Date.now()) {
      const { credentials } = await oAuth2Client.refreshAccessToken();
      fs.writeFileSync(TOKEN_FILE, JSON.stringify(credentials, null, 2));
      oAuth2Client.setCredentials(credentials);
    }
    return oAuth2Client;
  }
  throw new Error('No token found. Run: node booking_gmail_monitor.js --setup');
}

async function setupOAuth() {
  // Usage:
  //   Step 1: node booking_gmail_monitor.js --setup <client_id> <client_secret>
  //           → prints auth URL
  //   Step 2: node booking_gmail_monitor.js --setup <client_id> <client_secret> <auth_code>
  //           → saves token

  const args = process.argv.slice(3);
  const [client_id, client_secret, auth_code] = args;

  if (!client_id || !client_secret) {
    console.log('\n=== Booking.com Gmail Monitor — OAuth Setup ===\n');
    console.log('Step 1: Go to https://console.cloud.google.com/apis/credentials');
    console.log('        Create OAuth 2.0 credentials → Desktop App type');
    console.log('        Enable Gmail API: https://console.cloud.google.com/apis/library/gmail.googleapis.com\n');
    console.log('Step 2: Run with your credentials to get the auth URL:');
    console.log('        node booking_gmail_monitor.js --setup <client_id> <client_secret>\n');
    console.log('Step 3: Open the URL, authorize, then run with the code:');
    console.log('        node booking_gmail_monitor.js --setup <client_id> <client_secret> <auth_code>');
    process.exit(0);
  }

  const REDIRECT_URI = 'http://localhost:9876';
  const creds = { client_id: client_id.trim(), client_secret: client_secret.trim(), redirect_uri: REDIRECT_URI };
  fs.writeFileSync(CREDS_FILE, JSON.stringify(creds, null, 2));
  fs.chmodSync(CREDS_FILE, 0o600);

  const oAuth2Client = new google.auth.OAuth2(creds.client_id, creds.client_secret, REDIRECT_URI);

  if (!auth_code) {
    // Start a local server to capture the redirect automatically
    const http = require('http');
    const url = require('url');

    const authUrl = oAuth2Client.generateAuthUrl({
      access_type: 'offline',
      scope: ['https://www.googleapis.com/auth/gmail.readonly'],
    });

    console.log('\nStarting local server on port 9876 to capture auth code...');
    console.log('\nOpen this URL in your browser:\n');
    console.log(authUrl);
    console.log('\nWaiting for redirect...');

    await new Promise((resolve, reject) => {
      const server = http.createServer(async (req, res) => {
        const parsed = url.parse(req.url, true);
        const code = parsed.query.code;
        if (!code) {
          res.end('No code received.');
          return;
        }
        res.end('<h1>Authorization successful! You can close this tab.</h1>');
        server.close();
        try {
          const { tokens } = await oAuth2Client.getToken(code);
          fs.writeFileSync(TOKEN_FILE, JSON.stringify(tokens, null, 2));
          fs.chmodSync(TOKEN_FILE, 0o600);
          console.log('\nSetup complete. Token saved.');
          resolve();
        } catch (e) {
          reject(e);
        }
      });
      server.listen(9876, () => console.log('Listening on http://localhost:9876'));
      server.on('error', reject);
    });
    process.exit(0);
  }

  // Manual code path (fallback)
  const { tokens } = await oAuth2Client.getToken(auth_code.trim());
  fs.writeFileSync(TOKEN_FILE, JSON.stringify(tokens, null, 2));
  fs.chmodSync(TOKEN_FILE, 0o600);
  console.log('Setup complete. Token saved.');
  process.exit(0);
}

// ── reservation parsing ───────────────────────────────────────────────────────

function parseResId(emailBody) {
  // Email body contains a link like: booking.html?res_id=1234567890&hotel_id=...
  const m = emailBody.match(/res_id=(\d+)/);
  return m ? m[1] : null;
}

async function fetchReservationDetails(resId) {
  // Log into Booking.com and fetch check-in/checkout, guest name, and phone number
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
    await page.goto('https://admin.booking.com/', { waitUntil: 'load', timeout: 30000 });
    await page.waitForTimeout(6000);
    const u = await page.waitForSelector('input[name="loginname"]', { timeout: 30000, state: 'visible' });
    await u.fill(creds.booking_com.email);
    await page.keyboard.press('Enter');
    await page.waitForTimeout(2000);
    const pw = await page.waitForSelector('input[type="password"]', { timeout: 12000, state: 'visible' });
    await pw.fill(creds.booking_com.password);
    await page.keyboard.press('Enter');
    await page.waitForURL('**admin.booking.com**hotel_id**', { timeout: 20000 });
    await page.waitForTimeout(2000);
    const ses = page.url().match(/ses=([^&]+)/)[1];

    const resUrl = `https://admin.booking.com/hotel/hoteladmin/extranet_ng/manage/booking.html?res_id=${resId}&hotel_id=${process.env.BOOKING_HOTEL_ID}&lang=xu&ses=${ses}`;
    await page.goto(resUrl, { waitUntil: 'load', timeout: 30000 });
    await page.waitForTimeout(4000);

    // Click "Show phone number" to reveal real guest phone
    const showPhoneBtn = await page.$('a:has-text("Show phone number"), button:has-text("Show phone number")');
    if (showPhoneBtn) {
      await showPhoneBtn.click();
      await page.waitForTimeout(2000);
    }

    const text = await page.evaluate(() => document.body.innerText);

    // Parse check-in and check-out
    const checkinMatch = text.match(/check.in[:\s]+(?:\w+,?\s+)?(\w+\s+\d{1,2},?\s+\d{4}|\d{1,2}\s+\w+\s+\d{4})/i);
    const checkoutMatch = text.match(/check.out[:\s]+(?:\w+,?\s+)?(\w+\s+\d{1,2},?\s+\d{4}|\d{1,2}\s+\w+\s+\d{4})/i);

    if (!checkinMatch || !checkoutMatch) {
      console.log('Could not parse dates from reservation page. Page text sample:', text.substring(0, 500));
      return null;
    }

    const normalize = (str) => {
      const d = new Date(str);
      return isNaN(d.getTime()) ? null : d.toISOString().slice(0, 10);
    };

    // Parse guest name
    let guestName = 'Guest Booking';
    const nameMatch = text.match(/(?:guest name)[:\s]+([A-Z][a-zA-Z'-]+(?: [A-Z][a-zA-Z'-]+)+)/i);
    if (nameMatch) guestName = nameMatch[1].trim();

    // Parse phone — revealed after clicking "Show phone number"
    let phone = null;
    const phonePatterns = [
      /(\+1\s?\d{3}\s?\d{3}\s?\d{4})/,
      /(\+\d[\d\s\-]{7,18}\d)/,
      /(?:phone|mobile|telephone)[:\s#*]+([+0-9()\s.\-]{7,20})/i,
    ];
    for (const pat of phonePatterns) {
      const m = text.match(pat);
      if (m) {
        const digits = m[1].replace(/\D/g, '');
        if (digits.length >= 10) { phone = digits; break; }
      }
    }

    console.log(`  Guest: ${guestName}, Phone: ${phone || 'not yet available'}`);

    return {
      checkin: normalize(checkinMatch[1]),
      checkout: normalize(checkoutMatch[1]),
      guestName,
      phone,
    };
  } finally {
    await browser.close();
  }
}

// Keep old name as alias for any callers
const fetchReservationDates = (resId) => fetchReservationDetails(resId);

function tryAddAugustPin({ resId, checkin, checkout, guestName, phone }) {
  if (!phone) return null;
  // Access window: 2pm check-in day → 12:30pm checkout day (Toronto = UTC-4 in EDT)
  const checkinISO = new Date(`${checkin}T18:00:00.000Z`).toISOString();   // 2pm EDT
  const checkoutISO = new Date(`${checkout}T16:30:00.000Z`).toISOString(); // 12:30pm EDT
  const booking = { guest_name: guestName || 'Guest', phone, checkin: checkinISO, checkout: checkoutISO };
  console.log(`  Adding August PIN for ${guestName} (phone: ***${phone.slice(-4)})...`);
  const r = spawnSync('python3', [AUGUST_PIN_SCRIPT, JSON.stringify(booking)], { timeout: 30000, encoding: 'utf8' });
  if (r.status !== 0) {
    console.log(`  August PIN script error: ${r.stderr}`);
    return null;
  }
  try {
    return JSON.parse(r.stdout);
  } catch {
    return null;
  }
}

function schedule72hPinCheck(resId, checkin, checkout, guestName) {
  // Fire at 2pm EDT on check-in day minus 3 days = same time 72h earlier
  const checkinDate = new Date(`${checkin}T18:00:00.000Z`); // 2pm EDT
  const triggerTime = new Date(checkinDate.getTime() - 72 * 60 * 60 * 1000);

  // If trigger time is already in the past, skip scheduling — too late
  if (triggerTime <= new Date()) {
    console.log(`  72h trigger time already passed for res #${resId} — skipping cron schedule.`);
    return false;
  }

  const min = triggerTime.getMinutes();
  const hour = triggerTime.getHours(); // server is EDT, so local hours = EDT
  const day = triggerTime.getDate();
  const month = triggerTime.getMonth() + 1;
  const safeGuest = guestName.replace(/'/g, '');
  const cmd = `node ${PIN_72H_SCRIPT} ${resId} ${checkin} ${checkout} '${safeGuest}'`;
  const entry = `${min} ${hour} ${day} ${month} * ${cmd} >> /home/user/logs/booking_pin_check.log 2>&1 # booking-pin-${resId}`;

  try {
    const current = execSync('crontab -l 2>/dev/null || true').toString();
    // Avoid duplicate entries
    if (current.includes(`# booking-pin-${resId}`)) {
      console.log(`  Cron entry for res #${resId} already exists.`);
      return true;
    }
    const updated = current.trimEnd() + '\n' + entry + '\n';
    execSync(`echo ${JSON.stringify(updated)} | crontab -`);
    console.log(`  Scheduled 72h PIN check for res #${resId} at ${triggerTime.toLocaleString('en-CA', { timeZone: 'America/Toronto' })} ET`);
    return true;
  } catch (e) {
    console.log(`  Failed to schedule cron for res #${resId}: ${e.message}`);
    return false;
  }
}

// ── state management ──────────────────────────────────────────────────────────

function loadState() {
  if (fs.existsSync(STATE_FILE)) {
    return JSON.parse(fs.readFileSync(STATE_FILE, 'utf8'));
  }
  return { processedIds: [], lastCheck: new Date(Date.now() - 24 * 3600 * 1000).toISOString() };
}

function saveState(state) {
  fs.writeFileSync(STATE_FILE, JSON.stringify(state, null, 2));
  fs.chmodSync(STATE_FILE, 0o600);
}

// ── main monitor ──────────────────────────────────────────────────────────────

async function monitor() {
  const auth = await authorize();
  const gmail = google.gmail({ version: 'v1', auth });
  const state = loadState();

  console.log(`[${etTimestamp()}] Checking Gmail for new Booking.com reservation emails...`);

  // Search for new Booking.com reservation emails since last check
  const afterDate = new Date(state.lastCheck);
  const afterSeconds = Math.floor(afterDate.getTime() / 1000);

  const res = await gmail.users.messages.list({
    userId: 'me',
    q: `from:noreply@booking.com subject:"New booking!" after:${afterSeconds}`,
    maxResults: 20,
  });

  const messages = res.data.messages || [];
  console.log(`Found ${messages.length} new message(s).`);

  let newReservations = [];

  for (const msg of messages) {
    if (state.processedIds.includes(msg.id)) continue;

    const full = await gmail.users.messages.get({
      userId: 'me',
      id: msg.id,
      format: 'full',
    });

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

    const resId = parseResId(body);
    if (resId) {
      console.log(`  Found res_id: ${resId}. Fetching details from Extranet...`);
      const details = await fetchReservationDetails(resId);
      if (details && details.checkin && details.checkout) {
        console.log(`  Dates: check-in ${details.checkin}, check-out ${details.checkout}`);
        cacheReservation(resId, details);
        insertIntoLiveFeeds(resId, details);
        newReservations.push({ ...details, resId, subject, msgId: msg.id });
      } else {
        console.log(`  Could not fetch details for res_id ${resId}.`);
      }
    } else {
      console.log(`  Could not find res_id in email body.`);
    }

    state.processedIds.push(msg.id);
    // Keep only last 200 processed IDs
    if (state.processedIds.length > 200) state.processedIds = state.processedIds.slice(-200);
  }

  state.lastCheck = new Date().toISOString();
  saveState(state);

  // Block dates and set August PIN for each new reservation
  for (const res of newReservations) {
    console.log(`Blocking dates for reservation (${res.checkin} → ${res.checkout})...`);
    const blockResult = spawnSync('node', [
      path.join(__dirname, 'booking_block_dates.js'),
      res.checkin,
      res.checkout,
    ], { stdio: 'inherit', timeout: 180000 });

    const blocked = blockResult.status === 0;
    let pinStatus = '';

    if (res.phone) {
      const pinResult = tryAddAugustPin(res);
      if (pinResult?.status === 'ok') {
        pinStatus = `\n🔑 August PIN *${pinResult.pin}* programmed (last 4 of guest phone).`;
      } else if (pinResult?.status === 'skipped') {
        pinStatus = `\n🔑 August PIN already set.`;
      } else {
        const scheduled = schedule72hPinCheck(res.resId, res.checkin, res.checkout, res.guestName || 'Guest');
        pinStatus = scheduled
          ? `\n⏳ PIN will be set automatically 72h before check-in.`
          : `\n⚠️ August PIN failed and 72h check could not be scheduled — add PIN manually.`;
      }
    } else {
      const scheduled = schedule72hPinCheck(res.resId, res.checkin, res.checkout, res.guestName || 'Guest');
      pinStatus = scheduled
        ? `\n⏳ Guest phone not yet available — PIN check scheduled for 72h before check-in.`
        : `\n⚠️ Guest phone not available and 72h check could not be scheduled — monitor manually.`;
    }

    if (blocked) {
      sendTelegram(
        `✅ New Booking.com reservation #${res.resId}\n\nGuest: ${res.guestName}\nCheck-in: ${res.checkin} → Check-out: ${res.checkout}\nAuto-blocked: ${addDays(res.checkin, -1)} (day before) and ${res.checkout} (checkout day).${pinStatus}`
      );
    } else {
      sendTelegram(
        `⚠️ New Booking.com reservation #${res.resId} — date blocking FAILED.\n\nGuest: ${res.guestName}\nCheck-in: ${res.checkin} → Check-out: ${res.checkout}\nPlease block manually: ${addDays(res.checkin, -1)} and ${res.checkout}.${pinStatus}`
      );
    }
  }

  if (newReservations.length === 0) {
    console.log('No new reservations found.');
  } else {
    refreshDashboard();
  }
}

function addDays(dateStr, days) {
  const d = new Date(dateStr + 'T12:00:00');
  d.setDate(d.getDate() + days);
  return d.toISOString().slice(0, 10);
}

// ── entry point ───────────────────────────────────────────────────────────────

if (process.argv.includes('--setup')) {
  setupOAuth().catch(err => { console.error(err.message); process.exit(1); });
} else {
  monitor().catch(err => {
    console.error('Monitor error:', err.message);
    sendTelegram(`⚠️ Booking.com Gmail monitor error: ${err.message}`);
    process.exit(1);
  });
}
