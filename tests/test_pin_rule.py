"""The access rule for a guest is derived from a Booking.com reservation. Dry run, no API calls."""
import json, pathlib, subprocess, sys, unittest

LOCK = pathlib.Path(__file__).resolve().parent.parent / "rental" / "lock"


def dry_run(reservation):
    out = subprocess.run(
        [sys.executable, "august_booking_pin.py", "--dry-run"],
        input=json.dumps(reservation), capture_output=True, text=True, cwd=LOCK, check=True,
    ).stdout
    return json.loads(out[out.index("{"):])


class PinRule(unittest.TestCase):
    sample = json.loads((LOCK / "sample_booking.json").read_text())

    def test_pin_is_last_four_digits_of_phone(self):
        self.assertEqual(dry_run(self.sample)["pin"], "9149")

    def test_window_is_two_pm_to_twelve_thirty_local_in_utc(self):
        res = dry_run(self.sample)
        self.assertEqual(res["access_start"], "2026-12-12T19:00:00.000Z")  # 2 PM EST
        self.assertEqual(res["access_end"], "2026-12-14T17:30:00.000Z")    # 12:30 PM EST

    def test_dst_is_respected(self):
        res = dry_run({**self.sample, "checkin": "2026-07-10", "checkout": "2026-07-12"})
        self.assertEqual(res["access_start"], "2026-07-10T18:00:00.000Z")  # 2 PM EDT


if __name__ == "__main__":
    unittest.main()
