#!/usr/bin/env node
/**
 * Gmail monitor for Airbnb CANCELLATION emails.
 *
 * Why this exists: airbnb_calendar_monitor.py (every 15 min) only diffs against
 * the 5 events HA's rental_control calendar currently exposes. A reservation
 * cancelled before it ever entered that 5-slot window (i.e. cancelled while still
 * far in the future) is invisible to that diff — nothing to detect a removal of.
 * This script closes that gap by reading the cancellation emails directly, which
 * Airbnb sends regardless of how far out the booking was.
 *
 * Airbnb's calendar (and therefore the dashboard, which reads that same calendar
 * live) already self-corrects once a cancelled reservation is gone — no local
 * "cancelled ids" exclusion file is needed the way Booking.com needed one.
 * This script's job is just: notify Sami immediately, and nudge a dashboard
 * refresh in case the booking was already in the visible window.
 */

const { google } = require('googleapis');
const { spawnSync } = require('child_process');
const fs = require('fs');
const https = require('https');

const DASHBOARD_COLLECT_SCRIPT = '/home/user/.openclaw/workspace/bookings-dashboard/collect.py';
const STATE_FILE = '/home/user/.airbnb_gmail_cancel_state.json';
const CREDS_FILE = '/home/user/.google_oauth_credentials.json';
const TOKEN_FILE = '/home/user/.google_oauth_token.json';
const TELEGRAM_CHAT_ID = '<TELEGRAM_CHAT_ID>';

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
  if (!token) { console.log('WARNING: no Telegram token found'); return; }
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

// ── OAuth (shared with the Booking.com Gmail monitors) ────────────────────────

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

// ── parsing ───────────────────────────────────────────────────────────────────

const MONTHS = { jan: 0, feb: 1, mar: 2, apr: 3, may: 4, jun: 5, jul: 6, aug: 7, sep: 8, oct: 9, nov: 10, dec: 11 };

// Subject examples:
//   "Cancelled: Reservation HMCE5HD4ZF for Feb 12–14, 2027"
//   "Cancelled: Reservation HM4N4WRCZQ for Jan 30–Feb 2, 2027"
function parseSubject(subject) {
  const idMatch = subject.match(/Reservation\s+([A-Z0-9]{6,14})\s+for\s+(.+)$/);
  if (!idMatch) return null;
  const resCode = idMatch[1];
  const dateRange = idMatch[2].trim();

  const rangeMatch = dateRange.match(/^([A-Za-z]+)\s+(\d{1,2})[–—-](?:([A-Za-z]+)\s+)?(\d{1,2}),\s*(\d{4})$/);
  if (!rangeMatch) return { resCode, checkin: null, checkout: null, rawRange: dateRange };

  const [, startMonName, startDay, endMonName, endDay, yearStr] = rangeMatch;
  const startMon = MONTHS[startMonName.slice(0, 3).toLowerCase()];
  const endMon = endMonName ? MONTHS[endMonName.slice(0, 3).toLowerCase()] : startMon;
  const year = parseInt(yearStr, 10);
  if (startMon === undefined || endMon === undefined) return { resCode, checkin: null, checkout: null, rawRange: dateRange };

  const endYear = endMon < startMon ? year + 1 : year;
  const pad = (n) => String(n).padStart(2, '0');
  const checkin = `${year}-${pad(startMon + 1)}-${pad(parseInt(startDay, 10))}`;
  const checkout = `${endYear}-${pad(endMon + 1)}-${pad(parseInt(endDay, 10))}`;
  return { resCode, checkin, checkout, rawRange: dateRange };
}

function parseGuestName(body) {
  const m = body.match(/your guest\s+([A-Za-z][A-Za-z'\-]*(?:\s+[A-Za-z][A-Za-z'\-]*)?)\s+had to cancel/i);
  return m ? m[1].trim() : null;
}

function parseListing(body) {
  const m = body.match(/Listing #\d+\s*\n+\s*(.+)/);
  return m ? m[1].trim() : null;
}

// ── dashboard refresh ─────────────────────────────────────────────────────────

function refreshDashboard() {
  const result = spawnSync('python3', [DASHBOARD_COLLECT_SCRIPT], { encoding: 'utf8', timeout: 60000 });
  if (result.status !== 0) {
    console.error('Dashboard refresh failed:', result.stderr || result.error);
  } else {
    console.log('Dashboard refreshed.');
  }
}

// ── main monitor ──────────────────────────────────────────────────────────────

async function monitor() {
  const auth = await authorize();
  const gmail = google.gmail({ version: 'v1', auth });
  const state = loadState();

  console.log(`[${etTimestamp()}] Checking Gmail for new Airbnb cancellation emails...`);

  const afterSeconds = Math.floor(new Date(state.lastCheck).getTime() / 1000);
  const res = await gmail.users.messages.list({
    userId: 'me',
    q: `from:automated@airbnb.com subject:"Cancelled: Reservation" after:${afterSeconds}`,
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

    const parsed = parseSubject(subject);
    state.processedIds.push(msg.id);
    if (state.processedIds.length > 200) state.processedIds = state.processedIds.slice(-200);

    if (!parsed) {
      console.log('  Could not parse reservation code from subject.');
      sendTelegram(`⚠️ Airbnb cancellation email detected but couldn't be parsed.\nSubject: ${subject}\nCheck Gmail directly.`);
      continue;
    }

    cancellations.push({
      ...parsed,
      guestName: parseGuestName(body) || 'Airbnb guest',
      listing: parseListing(body),
      subject,
    });
  }

  state.lastCheck = new Date().toISOString();
  saveState(state);

  for (const c of cancellations) {
    const dateStr = c.checkin && c.checkout ? `${c.checkin} → ${c.checkout}` : c.rawRange;
    console.log(`Cancellation ${c.resCode}: ${dateStr}`);
    sendTelegram(
      `🚫 Airbnb CANCELLATION — ${c.resCode}\n\n` +
      `Guest: ${c.guestName}\n` +
      `Was: ${dateStr}${c.listing ? `\nListing: ${c.listing}` : ''}\n\n` +
      `Airbnb's own calendar already reflects these dates as open; dashboard refresh triggered.`
    );
  }

  if (cancellations.length > 0) {
    refreshDashboard();
  } else {
    console.log('No new cancellations.');
  }
}

if (require.main === module) {
  monitor()
    .then(() => process.exit(0))
    .catch(err => {
      console.error('Airbnb cancellation monitor error:', err.message);
      sendTelegram(`⚠️ Airbnb cancellation monitor error: ${err.message}`);
      process.exit(1);
    });
}
