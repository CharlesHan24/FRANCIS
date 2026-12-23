from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ctrl.timing import (
    Digest,
    FAST,
    SLOW,
    SYNC,
    WRAP,
    digest_events,
    read_csv,
    summarize,
    write_csv,
)
from ptp.ptp_header import stable_since


class TimingTests(unittest.TestCase):
    def test_detection_estimate_uses_fast_anchor_only(self):
        events = [(0, SYNC), (62000, FAST), (69000, FAST), (301000, SLOW)]
        raw = summarize(reversed(events))
        self.assertEqual(raw["first_event_to_last_fast_us"], 69)
        self.assertEqual(raw["first_fast_to_last_slow_us"], 239)
        self.assertNotIn("estimated_failure_to_last_fast_us", raw)
        result = summarize(events, estimate=True)
        self.assertEqual(result["estimated_failure_to_last_fast_us"], [107, 157])
        self.assertEqual(result["estimated_failure_to_last_slow_us"], [339, 389])

    def test_missing_markers(self):
        self.assertIsNone(summarize([])["first_event_to_last_fast_us"])
        result = summarize([(0, SYNC), (2000, SLOW)], estimate=True)
        self.assertEqual(result["first_event_to_last_slow_us"], 2)
        self.assertIsNone(result["estimated_failure_to_last_slow_us"])
        self.assertIsNone(summarize([(0, SLOW), (1, FAST)])["first_fast_to_last_slow_us"])

    def test_out_of_order_and_wrap(self):
        records = [
            Digest(ts, 0, kind, 0, 0, 1)
            for ts, kind in [(500, FAST), (WRAP - 500, SYNC), (501, SLOW)]
        ]
        result = summarize(digest_events(records))
        self.assertEqual(result["first_event_to_last_slow_us"], 1.001)
        self.assertEqual(result["first_fast_to_last_slow_us"], 0.001)

    def test_round_trip(self):
        rows = [Digest(1234567890123, 4, FAST, 1, 2, 3)]
        with TemporaryDirectory() as folder:
            path = Path(folder) / "test.csv"
            write_csv(path, rows)
            self.assertEqual(list(read_csv(path)), rows)
            with self.assertRaises(FileExistsError):
                write_csv(path, rows)

    def test_announce_final_sequence(self):
        def packet(priority):
            return (
                bytes(12)
                + bytes.fromhex("88f7 0b02 0040")
                + bytes(43)
                + bytes([priority])
                + bytes(16)
            )

        frames = [(Decimal(i), packet(priority)) for i, priority in enumerate((1, 2, 1, 1))]
        self.assertEqual(stable_since(frames, Decimal("0.5")), 1500000)
        self.assertIsNone(stable_since(frames[:-1], Decimal("0.5")))
        self.assertIsNone(stable_since([], 0))
