#!/usr/bin/env node
for (const k of ["HTTP_PROXY","HTTPS_PROXY","http_proxy","https_proxy","ALL_PROXY","all_proxy"]) delete process.env[k]; // proxyfix: local proxy breaks browsers
/**
 * One-shot script: check Booking.com for guest phone, add last 4 digits to August lock.
 * Scheduled automatically by booking_gmail_monitor.js 72h before check-in.
 * Usage: node booking_pin_72h_check.js <resId> <checkin> <checkout> <"Guest Name">
 * Self-removes from crontab after running.
 */

const { chromium } = require('playwright');
const { execSync, spawnSync } = require('child_process');
const fs = require('fs');
const https = require('https');

const [resId, checkin, checkout, guestName = 'Guest Booking'] = process.argv.slice(2);

const HOTEL_ID = process.env.BOOKING_HOTEL_ID;
const AUGUST_PIN_SCRIPT = '/home/user/.openclaw/workspace/scripts/august_booking_pin.py';
const TELEGRAM_CHAT_ID = '<TELEGRAM_CHAT_ID>';
const LOG_FILE = '/home/user/logs/booking_pin_check.log';

function log(msg) {
  const ts = new Date().toLocaleString('en-CA', { timeZone: 'America/Toronto', hour12: false });
  const line = `[${ts}] ${msg}`;
  console.log(line);
  try { fs.appendFileSync(LOG_FILE, line + '\n'); } catch {}
}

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

function removeSelfFromCrontab() {
  try {
    const current = execSync('crontab -l 2>/dev/null || true').toString();
    const filtered = current.split('\n')
      .filter(line => !line.includes(`# booking-pin-${resId}`))
      .join('\n');
    execSync(`echo ${JSON.stringify(filtered)} | crontab -`);
    log(`Removed crontab entry for res #${resId}`);
  } catch (e) {
    log(`Warning: could not remove crontab entry: ${e.message}`);
  }
}

async function fetchGuestPhone() {
  const creds = JSON.parse(
    execSync('openssl enc -aes-256-cbc -d -pbkdf2 -in /home/user/.credentials.vault -pass file:/home/user/.vault_key').toString()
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

    const resUrl = `https://admin.booking.com/hotel/hoteladmin/extranet_ng/manage/booking.html?res_id=${resId}&hotel_id=${HOTEL_ID}&lang=xu&ses=${ses}`;
    await page.goto(resUrl, { waitUntil: 'load', timeout: 30000 });
    await page.waitForTimeout(4000);

    // Click "Show phone number" to reveal real guest phone
    const showPhoneBtn = await page.$('a:has-text("Show phone number"), button:has-text("Show phone number")');
    if (showPhoneBtn) {
      await showPhoneBtn.click();
      await page.waitForTimeout(2000);
    }

    const text = await page.evaluate(() => document.body.innerText);
    const phonePatterns = [
      /(\+1\s?\d{3}\s?\d{3}\s?\d{4})/,
      /(\+\d[\d\s\-]{7,18}\d)/,
      /(?:phone|mobile|telephone)[:\s#*]+([+0-9()\s.\-]{7,20})/i,
    ];
    for (const pat of phonePatterns) {
      const m = text.match(pat);
      if (m) {
        const digits = m[1].replace(/\D/g, '');
        if (digits.length >= 10) return digits;
      }
    }
    return null;
  } finally {
    await browser.close();
  }
}

(async () => {
  if (!resId || !checkin || !checkout) {
    console.error('Usage: node booking_pin_72h_check.js <resId> <checkin> <checkout> ["Guest Name"]');
    process.exit(1);
  }

  log(`72h PIN check starting — res #${resId}, guest: ${guestName}, check-in: ${checkin}`);

  let phone;
  try {
    phone = await fetchGuestPhone();
  } catch (e) {
    log(`Error fetching guest phone: ${e.message}`);
    sendTelegram(`⚠️ August PIN 72h check failed for reservation #${resId}: ${e.message}`);
    removeSelfFromCrontab();
    process.exit(1);
  }

  if (!phone) {
    log(`Phone still not available for res #${resId}. PIN not set.`);
    sendTelegram(`⚠️ Booking.com still hasn't released the phone number for reservation #${resId} (${guestName}, check-in ${checkin}). Please add the August PIN manually.`);
    removeSelfFromCrontab();
    process.exit(0);
  }

  log(`Phone found: ***${phone.slice(-4)}`);

  // Access window: 2pm check-in → 11:30am checkout (EDT = UTC-4)
  const checkinISO = new Date(`${checkin}T18:00:00.000Z`).toISOString();
  const checkoutISO = new Date(`${checkout}T15:30:00.000Z`).toISOString();

  const booking = {
    guest_name: guestName,
    phone,
    checkin: checkinISO,
    checkout: checkoutISO,
  };

  const r = spawnSync('python3', [AUGUST_PIN_SCRIPT, JSON.stringify(booking)], { timeout: 30000, encoding: 'utf8' });
  if (r.status !== 0) {
    log(`August PIN script error: ${r.stderr}`);
    sendTelegram(`⚠️ August PIN failed for reservation #${resId} (${guestName}): ${r.stderr}`);
    removeSelfFromCrontab();
    process.exit(1);
  }

  let result;
  try { result = JSON.parse(r.stdout); } catch { result = { status: 'unknown', raw: r.stdout }; }
  log(`PIN result: ${JSON.stringify(result)}`);

  if (result.status === 'ok') {
    sendTelegram(`🔑 August PIN *${result.pin}* set for reservation #${resId}\nGuest: ${guestName}\nCheck-in: ${checkin} → Check-out: ${checkout}`);
  } else if (result.status === 'skipped') {
    sendTelegram(`ℹ️ August PIN already set for reservation #${resId} (${guestName})`);
  } else {
    sendTelegram(`⚠️ August PIN issue for reservation #${resId}: ${JSON.stringify(result)}`);
  }

  removeSelfFromCrontab();
  process.exit(0);
})();
