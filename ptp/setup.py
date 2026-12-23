"""Run LinuxPTP on an isolated Linux test host with network namespaces."""

import argparse
from contextlib import ExitStack
from pathlib import Path
import random
import subprocess
import time

from ctrl.capture import capture, stop
from ctrl.topology import Topology

HERE = Path(__file__).resolve().parent
ANNOUNCE_INTERVAL = 2**-8  # logAnnounceInterval in both configuration files


def ns(node):
    return ["ip", "netns", "exec", f"ns{node}"]


def iface(graph, node, peer):
    return f"veth{graph.ingress(node,peer)}"


def command(*args):
    subprocess.run(args, check=True)


def build(graph):
    with ExitStack() as rollback:
        for node in range(graph.n):
            name = f"ns{node}"
            command("ip", "netns", "add", name)
            rollback.callback(command, "ip", "netns", "delete", name)
        for node, peers in enumerate(graph.edge):
            for i, peer in enumerate(peers):
                if node > peer:
                    continue
                left = iface(graph, node, peer)
                right = iface(graph, peer, node)
                command(
                    *ns(node), "ip", "link", "add", left, "type", "veth", "peer", "name", right
                )
                command(*ns(node), "ip", "link", "set", right, "netns", f"ns{peer}")
                for end, device, addr in ((node, left, i), (peer, right, 254 - i)):
                    command(*ns(end), "ip", "link", "set", device, "up")
                    command(
                        *ns(end), "ip", "addr", "add", f"10.0.{node}.{addr}/32", "dev", device
                    )
        rollback.pop_all()


def verify(graph):
    # Refuse to run or tear down an unrelated set of namespaces.
    for node, peers in enumerate(graph.edge):
        for peer in peers:
            subprocess.run(
                [*ns(node), "ip", "link", "show", iface(graph, node, peer)],
                check=True,
                stdout=subprocess.DEVNULL,
            )


def trial(graph, output, seed):
    rng = random.Random(seed)
    output.mkdir(parents=True, exist_ok=False)
    interfaces = [(ns(u), iface(graph, u, v)) for u, row in enumerate(graph.edge) for v in row]
    with capture(output, interfaces), ExitStack() as cleanup:
        clocks = []
        for node, peers in enumerate(graph.edge):
            config = HERE / ("ptp4l_prio.conf" if node == 0 else "ptp4l.conf")
            args = [*ns(node), "chrt", "-f", "99", "ptp4l", "-2", "-S", "-f", str(config)]
            for peer in peers:
                args.extend(["-i", iface(graph, node, peer)])
            proc = subprocess.Popen(args)
            cleanup.callback(stop, proc)
            clocks.append(proc)
            time.sleep(0.05 * ANNOUNCE_INTERVAL)
            if proc.poll() is not None:
                raise RuntimeError(f"ptp4l failed on node {node}")

        time.sleep((15 + rng.random()) * ANNOUNCE_INTERVAL * 4)
        u, v = graph.failure
        with ExitStack() as restore:
            for node, peer in ((u, v), (v, u)):
                link = [*ns(node), "ip", "link", "set", "dev", iface(graph, node, peer)]
                command(*link, "down")
                restore.callback(command, *link, "up")
            sec, ns_part = divmod(time.time_ns(), 1_000_000_000)
            (output / "down_ts.txt").write_text(f"{sec}.{ns_part:09d}\n")
            time.sleep((40 + rng.random()) * ANNOUNCE_INTERVAL * 4)
            for node, clock in enumerate(clocks):
                if clock.poll() is not None:
                    raise RuntimeError(f"ptp4l exited early on node {node}")
            cleanup.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--build",
        type=int,
        choices=(0, 1, 2),
        default=0,
        help="0 reuse, 1 create and run, 2 remove this topology",
    )
    parser.add_argument("--output", type=Path, default=Path("runs/ptp"))
    parser.add_argument("--seed", type=int, default=0)
    args = parser.parse_args()
    graph = Topology("ptp")
    if args.build == 1:
        if args.output.exists():
            parser.error("Choose a new output directory")
        build(graph)
    else:
        verify(graph)
    if args.build == 2:
        for node in range(graph.n):
            command("ip", "netns", "delete", f"ns{node}")
        return
    trial(graph, args.output, args.seed)


if __name__ == "__main__":
    main()
