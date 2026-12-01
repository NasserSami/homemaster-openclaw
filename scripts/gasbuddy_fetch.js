for (const k of ["HTTP_PROXY","HTTPS_PROXY","http_proxy","https_proxy","ALL_PROXY","all_proxy"]) delete process.env[k]; // proxyfix: local proxy breaks browsers
// GasBuddy regular-gas prices near a point, via stealth browser (Cloudflare 403s plain curl).
// Usage: node gasbuddy_fetch.js <lat> <lng>   -> prints JSON {stations:[...]} to stdout. Exit 2 if blocked.
const { chromium } = require('playwright-extra');
const StealthPlugin = require('puppeteer-extra-plugin-stealth');
chromium.use(StealthPlugin());

const lat = parseFloat(process.argv[2]), lng = parseFloat(process.argv[3]);
const QUERY = `query LocationBySearchTerm($fuel: Int, $lat: Float, $lng: Float, $maxAge: Int) {
  locationBySearchTerm(lat: $lat, lng: $lng) {
    stations(fuel: $fuel, lat: $lat, lng: $lng, maxAge: $maxAge) {
      results { id name distance brands { name } address { line1 locality }
        prices { fuelProduct cash { price postedTime } credit { price postedTime } } }
    }
  }
}`;

(async () => {
  const browser = await chromium.launch({ headless: true });
  try {
    const context = await browser.newContext({
      userAgent: 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36',
      locale: 'en-CA',
    });
    const page = await context.newPage();
    await page.goto('https://www.gasbuddy.com/home', { waitUntil: 'domcontentloaded', timeout: 60000 });
    for (let i = 0; i < 25 && /just a moment|attention required/i.test(await page.title()); i++) await page.waitForTimeout(1000);
    if (/just a moment|attention required/i.test(await page.title())) { console.error('BLOCKED'); process.exit(2); }
    const out = await page.evaluate(async ({ q, lat, lng }) => {
      const csrf = window.gbcsrf || (document.documentElement.innerHTML.match(/gbcsrf\W+([^"']{5,})/) || [])[1] || '';
      const r = await fetch('/graphql', {
        method: 'POST',
        headers: { 'content-type': 'application/json', 'apollo-require-preflight': 'true', gbcsrf: csrf },
        body: JSON.stringify({ operationName: 'LocationBySearchTerm', variables: { fuel: 1, lat, lng, maxAge: 0 }, query: q }),
      });
      return { status: r.status, body: await r.text() };
    }, { q: QUERY, lat, lng });
    if (out.status !== 200) { console.error('HTTP ' + out.status + ' ' + out.body.slice(0, 300)); process.exit(3); }
    const results = JSON.parse(out.body).data.locationBySearchTerm.stations.results;
    process.stdout.write(JSON.stringify({ stations: results }));
  } finally { await browser.close(); }
})().catch(e => { console.error(e.message); process.exit(1); });
