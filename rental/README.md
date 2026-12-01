# Short-term rental guest access (Airbnb + Booking.com → smart lock)

![Flow](../docs/rental-flow.png)

## End to end: Booking.com reservation → door code in the August app

![Booking.com to August app, end to end](../docs/booking-to-august-e2e.png)

1. **Booking.com** emails a "New booking!" notice. It carries the reservation ID (`res_id`) but not the guest's phone.
2. **Gmail monitor** (`browser/booking_gmail_monitor.js`, every 15 min) finds it with the Gmail API (`from:noreply@booking.com subject:"New booking!"`) and pulls `res_id` with a regex.
3. **Playwright** logs into the Booking.com extranet, opens that reservation, clicks "Show phone number" and extracts guest name, check-in, check-out and phone.
4. **Access rule:** PIN = last 4 digits of the guest's phone; window = 2:00 PM on check-in day to 12:30 PM on checkout day, sent as UTC.
5. **`lock/august_booking_pin.py`** authenticates (cached token, or vault login with the email code read automatically) and lists the lock's PINs. If the PIN already exists it skips, so re-runs are safe.
6. **August cloud API:** `POST /users` creates the guest, then `POST /locks/{id}/pins` loads a `temporary` PIN with `DTSTART`/`DTEND`.
7. **The lock** receives it through its bridge, and the PIN goes from `loading` to `loaded`.
8. **August app:** the guest shows up in Guest List with access limited to the stay, and I get a Telegram confirmation.

Side paths: a 72-hour job re-reads the phone if Booking.com hid it at booking time, a modified booking replaces the PIN, a cancellation removes it (temporary PINs only), and a nightly job keeps the August login fresh.

Diagram source: `docs/src/booking-to-august-e2e.html` (rendered at 1920×1080 with headless Chromium).

I ran this end to end for my rental unit until I paused the business in Sept 2026. Its job: every guest gets their own door code, valid only during their stay, without me touching anything.

```
Booking.com / Airbnb email ──► Gmail monitor (every 15 min)
      │  new / modified / cancelled reservation
      ▼
Playwright logs into the host extranet ──► reads dates + guest phone
      │
      ▼
lock/august_booking_pin.py ──► August API: guest user + temporary PIN
      │  PIN = last 4 digits of guest phone
      │  active check-in 2 PM → checkout 12:30 PM
      ▼
Telegram confirmation to me  +  bookings dashboard (stays, AI guest notes)
Cancellation → PIN removed (temporary PINs only, never permanent codes)
72 h before check-in → PIN verified on the lock, alert if missing
```

| Folder | What |
|---|---|
| `browser/` | Gmail monitors for new, modified and cancelled bookings, Airbnb calendar monitor, 72-hour PIN check |
| `lock/` | August lock client: create/remove temporary PINs, nightly token check |
| `dashboard/` | Collector + small web server for upcoming stays |

Try it without a lock (works in any shell, including Windows cmd; needs `pip install requests`):
```
cd lock
python3 august_booking_pin.py --dry-run --show < sample_booking.json
```
`sample_booking.json` has the fields the Booking.com monitor extracts: reservation ID, guest name, phone and the check-in/checkout dates. `--show` prints each stage: the reservation going in, the access rule derived from it (PIN = last 4 of the phone, 2:00 PM to 12:30 PM Toronto time converted to UTC with real DST rules), and on a real run the exact request bodies sent to the August API plus its responses. `--wait` polls the lock until the PIN reports `loaded`.
Real runs need `AUGUST_API_KEY` and `AUGUST_LOCK_ID` (env) plus vault credentials. Booking monitors need `BOOKING_HOTEL_ID`.

Safety choices: idempotent (an existing PIN gets skipped), removal touches only `temporary` PINs, and the access window is sent to August in UTC with fixed check-in and checkout times.
