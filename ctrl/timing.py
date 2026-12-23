"""Summarize observations without inventing a failure timestamp."""

import argparse
import csv
import json
from pathlib import Path
from typing import NamedTuple

SYNC, ACK, DETECTION, RECIRC, ALGO_SYNC, FAST, SLOW, PING = range(8)
SYNC_NS = 50_000
MISSED_SYNCS = 3
WRAP = 1 << 48


class Digest(NamedTuple):
    timestamp_ns: int
    self_id: int
    msg_type: int
    round_id: int
    tree_id: int
    ingress_port: int


def write_csv(path, rows):
    with path.open("x", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(Digest._fields)
        writer.writerows(rows)


def read_csv(path):
    with path.open(newline="") as stream:
        reader = csv.reader(stream)
        if next(reader, None) != list(Digest._fields):
            raise ValueError("Expected a FRANCIS digest CSV")
        for row in reader:
            yield Digest(*map(int, row))


def digest_events(rows):
    # BFRT batches may arrive out of order. Unwrap against a common reference
    # for runs shorter than half the 48-bit timestamp period.
    origin = None
    for row in rows:
        if not 0 <= row.timestamp_ns < WRAP:
            raise ValueError("Expected a 48-bit timestamp")
        if origin is None:
            origin = row.timestamp_ns
        yield (row.timestamp_ns - origin + WRAP // 2) % WRAP - WRAP // 2, row.msg_type


def summarize(events, *, estimate=False):
    """Input is (nanoseconds, message type). Missing markers remain null."""
    times = {}
    count = 0
    start = None
    for timestamp, kind in events:
        count += 1
        start = timestamp if start is None else min(start, timestamp)
        lo, hi = times.get(kind, (timestamp, timestamp))
        times[kind] = min(lo, timestamp), max(hi, timestamp)

    report = {"event_count": count}
    first_fast = times[FAST][0] if FAST in times else None
    for kind, label in [(FAST, "fast"), (SLOW, "slow")]:
        end = times[kind][1] if kind in times else None
        report[f"first_event_to_last_{label}_us"] = (
            (end - start) / 1000 if end is not None else None
        )
        diff = None
        if first_fast is not None and end is not None and end >= first_fast:
            diff = end - first_fast
        report[f"first_fast_to_last_{label}_us"] = diff / 1000 if diff is not None else None
        if estimate:
            # Use the first observed FAST as a proxy for detection. A failure
            # between the last good sync and next sync leaves 2 to 3 periods.
            report[f"estimated_failure_to_last_{label}_us"] = (
                [(diff + k * SYNC_NS) / 1000 for k in (MISSED_SYNCS - 1, MISSED_SYNCS)]
                if diff is not None
                else None
            )
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path, help="Digest CSV or directory of model pcaps")
    parser.add_argument(
        "--estimate",
        action="store_true",
        help="Include a modeled 100–150 us detection delay on hardware",
    )
    args = parser.parse_args()
    if args.capture.is_dir():
        if args.estimate:
            parser.error("The 50 us model applies only to hardware digests")
        from .capture import model_events

        events = model_events(args.capture)
    else:
        events = digest_events(read_csv(args.capture))
    print(json.dumps(summarize(events, estimate=args.estimate), indent=2))


if __name__ == "__main__":
    main()
