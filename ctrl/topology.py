"""Port assignments are fixed before a failed link is removed from forwarding."""

from collections import deque
from itertools import accumulate


class Topology:
    def __init__(self, target, size=15):
        if target not in ("model", "hardware", "ptp"):
            raise ValueError("Unknown topology")
        if size != 15 and not (size == 20 and target == "model"):
            raise ValueError("Only the model supports the 20-node topology")
        self.target = target
        self.n = size
        self.hardware = target == "hardware"
        self.edge = [[] for _ in range(size)]
        pods = 4 if size == 20 else 3
        split = 2 if target == "model" else 1
        for core in range(pods):
            for pod in range(pods):
                self._connect(core, pods + 2 * pod + int(core >= split))
        for pod in range(pods):
            for agg in range(2):
                for leaf in range(2):
                    self._connect(pods + 2 * pod + agg, 3 * pods + 2 * pod + leaf)

        # The failed port must be last on both ends. P4 indexes the remaining
        # neighbors by their original bit positions. LinuxPTP keeps natural order.
        self.failure = (
            (4, 13)
            if size == 20
            else {"hardware": (0, 7), "model": (4, 2), "ptp": (0, 3)}[target]
        )
        if target != "ptp":
            u, v = self.failure
            for node, peer in ((u, v), (v, u)):
                links = self.edge[node]
                index = links.index(peer)
                links[index], links[-1] = links[-1], links[index]

        offsets = list(accumulate([0] + [len(row) for row in self.edge]))
        self.m = offsets[-1]
        self._ports = {
            (u, v): offsets[u] + i for u, row in enumerate(self.edge) for i, v in enumerate(row)
        }
        self.parent = [-1] * size
        self.children = [0] * size
        seen = {0}
        pending = deque([0])
        while pending:
            u = pending.popleft()
            for i, v in enumerate(self.edge[u]):
                if v not in seen:
                    seen.add(v)
                    self.parent[v] = self.ingress(v, u)
                    self.children[u] |= 1 << i
                    pending.append(v)

    def _connect(self, u, v):
        self.edge[u].append(v)
        self.edge[v].append(u)

    def ingress(self, node, peer):
        return self._ports[node, peer]

    def egress(self, node, peer):
        """MAC loopback delivers the packet on the peer's ingress port."""
        return self.ingress(peer, node) if self.hardware else self.ingress(node, peer)

    def fail_link(self):
        """Retain the original parent register so the switch detects missed syncs."""
        u, v = self.failure
        for node, peer in ((u, v), (v, u)):
            index = self.edge[node].index(peer)
            self.children[node] &= ~(1 << index)
            self.edge[node].remove(peer)
