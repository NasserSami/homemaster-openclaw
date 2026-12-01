#!/usr/bin/env python3
"""
Bookings dashboard — current and upcoming Airbnb + Booking.com stays.

Serves the snapshot written by collect.py. /api/refresh re-runs the collector
(Airbnb calendar + Gmail + cache only — it never logs into Booking.com; that
happens once a morning inside booking_automation.js).
"""
import json
import os
import subprocess
import threading
import time
from datetime import datetime
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path

PORT = int(os.environ.get("DASHBOARD_PORT", "8090"))
HERE = Path(__file__).resolve().parent
SNAPSHOT = Path.home() / ".bookings_dashboard.json"

_refresh_lock = threading.Lock()
_last_refresh = 0.0


def load_snapshot():
    try:
        return json.loads(SNAPSHOT.read_text())
    except (OSError, ValueError):
        return {"generatedAt": None, "bookings": [], "counts": {}, "error": "no snapshot yet"}


def refresh(min_interval=30):
    """Re-run the collector, rate-limited so a page refresh loop can't hammer it."""
    global _last_refresh
    with _refresh_lock:
        if time.time() - _last_refresh < min_interval:
            return {"ok": True, "skipped": "rate-limited"}
        r = subprocess.run(
            ["python3", str(HERE / "collect.py")],
            capture_output=True, text=True, timeout=300,
        )
        _last_refresh = time.time()
        return {"ok": r.returncode == 0, "stdout": r.stdout, "stderr": r.stderr}


PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Bookings — HomeMaster</title>
<style>
  :root {
    --bg:#0f1115; --card:#171a21; --line:#242832; --txt:#e6e8ee;
    --dim:#8b93a7; --abnb:#ff5a5f; --bcom:#3b82f6;
    --now:#22c55e; --warn:#f59e0b;
  }
  * { box-sizing:border-box; }
  body { margin:0; background:var(--bg); color:var(--txt);
         font:15px/1.5 ui-sans-serif,system-ui,-apple-system,"Segoe UI",sans-serif; }
  header { padding:22px 20px 14px; border-bottom:1px solid var(--line);
           display:flex; align-items:baseline; gap:14px; flex-wrap:wrap; }
  h1 { margin:0; font-size:20px; font-weight:600; letter-spacing:-.2px; }
  .meta { color:var(--dim); font-size:12.5px; }
  .wrap { max-width:900px; margin:0 auto; padding:18px 20px 60px; }
  .tiles { display:flex; gap:10px; flex-wrap:wrap; margin-bottom:22px; }
  .tile { background:var(--card); border:1px solid var(--line); border-radius:10px;
          padding:12px 16px; min-width:104px; }
  .tile b { display:block; font-size:22px; font-weight:600; }
  .tile span { color:var(--dim); font-size:12px; }
  h2 { font-size:13px; text-transform:uppercase; letter-spacing:.6px;
       color:var(--dim); font-weight:600; margin:26px 0 10px; }
  .card { background:var(--card); border:1px solid var(--line); border-left-width:3px;
          border-radius:10px; padding:14px 16px; margin-bottom:10px; }
  .card.abnb { border-left-color:var(--abnb); }
  .card.bcom { border-left-color:var(--bcom); }
  .card.current { border-left-color:var(--now); }
  .row1 { display:flex; align-items:baseline; gap:10px; flex-wrap:wrap; }
  .guest { font-weight:600; font-size:16px; }
  .pill { font-size:11px; padding:2px 8px; border-radius:999px;
          border:1px solid var(--line); color:var(--dim); }
  .pill.abnb { color:var(--abnb); border-color:#4a2326; }
  .pill.bcom { color:var(--bcom); border-color:#1e3a5f; }
  .pill.now  { color:var(--now);  border-color:#1b4332; }
  .pill.reply{ color:var(--warn); border-color:#4a3311; }
  .dates { color:var(--dim); font-size:13.5px; margin-top:5px; }
  .note { margin-top:10px; padding:10px 12px; background:#12151b;
          border:1px solid var(--line); border-radius:8px; font-size:14px; }
  .note b { color:var(--warn); font-weight:600; }
  .empty { color:var(--dim); padding:26px; text-align:center;
           border:1px dashed var(--line); border-radius:10px; }
  a { color:inherit; }
  button { background:var(--card); color:var(--txt); border:1px solid var(--line);
           border-radius:8px; padding:6px 13px; cursor:pointer; font-size:13px; }
  button:hover { border-color:#39405180; }
  .banner { background:#2a1f10; border:1px solid #4a3311; color:#f0c674;
            padding:10px 14px; border-radius:8px; font-size:13px; margin-bottom:18px; }
</style>
</head>
<body>
<header>
  <h1>🏠 Bookings</h1>
  <span class="meta" id="meta">loading…</span>
  <span style="flex:1"></span>
  <button onclick="refresh()">Refresh</button>
</header>
<div class="wrap" id="root"></div>

<script>
const fmt = d => new Date(d + "T12:00:00").toLocaleDateString("en-CA",
  { weekday:"short", month:"short", day:"numeric" });

function card(b) {
  const cls = b.status === "current" ? "current" : (b.platform === "Airbnb" ? "abnb" : "bcom");
  const plat = b.platform === "Airbnb" ? "abnb" : "bcom";
  const when = b.status === "current" ? "in residence"
    : b.daysUntil === 0 ? "arrives today"
    : b.daysUntil === 1 ? "arrives tomorrow"
    : `in ${b.daysUntil} days`;
  return `
    <div class="card ${cls}">
      <div class="row1">
        <span class="guest">${b.guest}</span>
        <span class="pill ${plat}">${b.platform}</span>
        ${b.status === "current" ? '<span class="pill now">Staying now</span>' : ""}
        ${b.needsReply ? '<span class="pill reply">Needs reply</span>' : ""}
      </div>
      <div class="dates">
        ${fmt(b.checkin)} → ${fmt(b.checkout)} · ${b.nights} night${b.nights === 1 ? "" : "s"} · ${when}
        ${b.phoneLast4 ? " · phone ••••" + b.phoneLast4 : ""}
        ${b.url ? ` · <a href="${b.url}" target="_blank" rel="noopener">open</a>` : ""}
      </div>
      ${(b.notes || []).map(n => `<div class="note"><b>Note</b> — ${n}</div>`).join("")}
    </div>`;
}

async function load() {
  const d = await (await fetch("/api/bookings")).json();
  const c = d.counts || {};
  const stale = !d.bookingFeedAt;
  document.getElementById("meta").textContent =
    d.generatedAt ? "updated " + new Date(d.generatedAt).toLocaleString("en-CA") : "no data";

  const cur = (d.bookings || []).filter(b => ["current","arriving","departing"].includes(b.status));
  const up  = (d.bookings || []).filter(b => b.status === "upcoming");

  document.getElementById("root").innerHTML = `
    ${stale ? '<div class="banner">Guest notes unavailable — the Booking.com inbox feed has not been written yet. It populates at the 9:00 AM run.</div>' : ""}
    <div class="tiles">
      <div class="tile"><b>${c.current ?? 0}</b><span>staying now</span></div>
      <div class="tile"><b>${c.upcoming ?? 0}</b><span>upcoming</span></div>
      <div class="tile"><b>${c.airbnb ?? 0}</b><span>Airbnb</span></div>
      <div class="tile"><b>${c.bookingcom ?? 0}</b><span>Booking.com</span></div>
    </div>
    <h2>Current</h2>
    ${cur.length ? cur.map(card).join("") : '<div class="empty">Nobody checked in right now</div>'}
    <h2>Upcoming</h2>
    ${up.length ? up.map(card).join("") : '<div class="empty">No upcoming bookings</div>'}
  `;
}

async function refresh() {
  document.getElementById("meta").textContent = "refreshing…";
  await fetch("/api/refresh", { method: "POST" });
  await load();
}

load();
setInterval(load, 300000);
</script>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype="application/json"):
        payload = body if isinstance(body, bytes) else body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        if self.path.startswith("/api/bookings"):
            self._send(200, json.dumps(load_snapshot()))
        elif self.path in ("/", "/index.html"):
            self._send(200, PAGE, "text/html; charset=utf-8")
        else:
            self._send(404, json.dumps({"error": "not found"}))

    def do_POST(self):
        if self.path.startswith("/api/refresh"):
            self._send(200, json.dumps(refresh()))
        else:
            self._send(404, json.dumps({"error": "not found"}))

    def log_message(self, fmt, *args):
        print(f"{datetime.now().isoformat(timespec='seconds')} {fmt % args}", flush=True)


if __name__ == "__main__":
    print(f"Bookings dashboard on :{PORT}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
