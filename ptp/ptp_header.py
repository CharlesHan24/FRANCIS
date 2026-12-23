"""Measure stability of PTPv2 Ethernet Announce messages after link failure."""

from contextlib import closing
import argparse
import csv
from decimal import Decimal
from pathlib import Path
import sys

from ctrl.topology import Topology


def announce(frame):
    # Ethernet header, PTPv2 common header (34 bytes), Announce body (30 bytes).
    if len(frame) < 78 or frame[12:14] != b"\x88\xf7":
        return None
    ptp = frame[14:]
    if ptp[0] & 15 != 0xB or ptp[1] & 15 != 2 or int.from_bytes(ptp[2:4], "big") < 64:
        return None
    # priority1, clock quality, priority2, grandmaster identity, steps removed
    return ptp[47:63]


def stable_since(packets, down):
    """First time in the final uninterrupted sequence of equal Announce states."""
    previous = start = None
    count = 0
    for ts, frame in packets:
        if ts < down:
            continue
        state = announce(frame)
        if state is None:
            continue
        if state != previous:
            previous, start, count = state, ts, 0
        count += 1
    return (start - down) * 1_000_000 if count >= 2 else None


def analyze(folder):
    from scapy.utils import RawPcapReader

    down = Decimal((folder / "down_ts.txt").read_text().strip())
    graph = Topology("ptp")
    for node, peers in enumerate(graph.edge):
        for peer in peers:
            port = graph.ingress(node, peer)
            with closing(RawPcapReader(str(folder / f"veth{port}.pcap"))) as reader:
                scale = Decimal(10**9 if reader.nano else 10**6)
                packets = ((meta.sec + Decimal(meta.usec) / scale, data) for data, meta in reader)
                yield node, peer, port, stable_since(packets, down)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    args = parser.parse_args()
    writer = csv.writer(sys.stdout)
    writer.writerow(["node", "peer", "port", "final_announce_sequence_start_us"])
    writer.writerows(analyze(args.capture))


if __name__ == "__main__":
    main()
