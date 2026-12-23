"""Run the matching controller against a freshly loaded FRANCIS pipeline."""

import argparse
from contextlib import nullcontext
import json
from pathlib import Path
import random
import time

from . import runtime, tables, multicast, timing
from .capture import capture, model_events
from .topology import Topology


def run(args):
    graph = Topology(args.target, args.n)
    if args.phase:
        graph.fail_link()
    roots = [1, 9, 6, 14] if graph.hardware else [1, 7, 5, 12]
    random.Random(args.trial).shuffle(roots)
    args.output.mkdir(parents=True, exist_ok=False)
    settings = {
        "target": args.target,
        "nodes": args.n,
        "phase": args.phase,
        "failed_link": graph.failure if args.phase else None,
        "trial": args.trial,
        "slow_roots": roots,
    }
    if graph.hardware:
        settings.update(
            bandwidth_mbps=args.bandwidth,
            capture_seconds=args.seconds,
            monitor_nodes=sorted(args.monitor) if args.monitor else list(range(args.n)),
        )
    (args.output / "settings.json").write_text(json.dumps(settings, indent=2) + "\n")
    with runtime.connect() as ctrl:
        ctrl.ports(graph)
        tables.registers(ctrl, graph, roots, graph.failure[1] if args.phase else None)
        tables.ingress(ctrl, graph, roots, args.monitor)
        multicast.configure(ctrl, graph)
        tables.egress(ctrl, graph)
        gen = runtime.Generator(ctrl, graph, args.bandwidth)
        interfaces = [([], f"veth{i}") for i in range(graph.m)]
        with nullcontext() if graph.hardware else capture(args.output, interfaces):
            with gen.running(timing.PING) if args.phase == 2 else nullcontext():
                with gen.running(timing.DETECTION):
                    if graph.hardware:
                        rows = list(ctrl.digests(args.seconds))
                        timing.write_csv(args.output / "digests.csv", rows)
                    else:
                        gen.wait(timing.DETECTION, 10)
                if args.phase == 2:
                    gen.wait(timing.PING, 55 if graph.hardware else 45)
            if not graph.hardware:
                time.sleep(2)

    events = timing.digest_events(rows) if graph.hardware else model_events(args.output)
    return timing.summarize(events)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", choices=("hardware", "model"))
    parser.add_argument(
        "--phase",
        "--test_phase",
        type=int,
        choices=(0, 1, 2),
        default=0,
        help="0 sync, 1 fail link, 2 also enable slow reconstruction",
    )
    parser.add_argument("--n", type=int, choices=(15, 20), default=15)
    parser.add_argument("--trial", type=int, default=0, help="Seed for slow-tree root order")
    parser.add_argument(
        "--bandwidth",
        type=int,
        choices=(10, 100, 1000),
        default=10,
        help="Hardware algorithm traffic rate in Mb/s",
    )
    parser.add_argument(
        "--monitor", "--monitor_node", help="Comma-separated hardware node IDs (default all)"
    )
    parser.add_argument(
        "--seconds", type=float, default=0.1, help="Hardware digest capture window"
    )
    parser.add_argument("--output", type=Path, required=True, help="New directory for this run")
    args = parser.parse_args()
    if args.n == 20:
        parser.error(
            "20 nodes overlap reserved ports 54/55. Only the 15-node port map is runnable."
        )
    if not 0 < args.seconds < timing.WRAP / 2e9:
        parser.error("Invalid capture window")
    if args.monitor is not None:
        if args.target != "hardware":
            parser.error("--monitor requires hardware")
        try:
            args.monitor = {int(node) for node in args.monitor.split(",")}
        except ValueError:
            parser.error("--monitor expects comma-separated integers")
        if not args.monitor.issubset(range(args.n)):
            parser.error("Monitor IDs must be between 0 and 14")
    print(json.dumps(run(args), indent=2))


if __name__ == "__main__":
    main()
