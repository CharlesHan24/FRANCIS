"""Generate replication groups in the same order as the original controllers."""

from itertools import product
from .tables import RECIRC_PORT
from .timing import SYNC, FAST, SLOW, PING

ALL = 0xF
FLAGS = (0, 1)
KEYS = [
    "hdr.pld.self_id",
    "ig_md.mcast_bitmap",
    "ig_md.is_algo_sync",
    "ig_md.unicast_port",
    "ig_md.to_recirc",
    "ig_md.to_ack",
    "hdr.msg_type.type",
]


def ping_replicas(graph):
    if not graph.hardware:
        return {0: list(range(graph.m))}
    # A replica per logical switch, then a ping to each switch itself.
    replicas = {u: [graph.egress(u, v) for v in peers] for u, peers in enumerate(graph.edge)}
    replicas[16] = [graph.egress(peers[0], u) for u, peers in enumerate(graph.edge)]
    return replicas


def rules(graph, node):
    peers = graph.edge[node]
    ports = {graph.ingress(node, v): graph.egress(node, v) for v in peers}
    broadcast = list(ports.values())
    unicast = [-1, *ports]

    for sync, port, ack, mask in product(FLAGS, unicast, FLAGS, (0, ALL)):
        replicas = {0: broadcast if mask else []}
        if sync:
            replicas[1] = broadcast
        if ack and port != -1:
            replicas[2] = [ports[port]]
        yield [node, mask, sync, port, 0, ack, FAST], replicas

    acks = (0,) if graph.hardware else FLAGS
    for sync, recirc, port, ack, mask in product(FLAGS, FLAGS, unicast, acks, (0, ALL)):
        if mask and port != -1:
            continue
        replicas = {}
        if port != -1:
            replicas[0] = [ports[port]]
        elif mask:
            replicas[0] = broadcast
        if sync:
            replicas[1] = broadcast
        if ack:
            replicas[2] = broadcast
        if recirc:
            replicas[3] = [RECIRC_PORT + int(graph.hardware)]
        yield [node, mask, sync, port, recirc, ack, SLOW], replicas

    yield [node, ALL, 0, -1, 0, 0, PING], ping_replicas(graph)
    for mask in range(1 << len(peers)):
        destinations = [p for i, p in enumerate(broadcast) if mask & (1 << i)]
        yield [node, mask, 0, -1, 0, 0, SYNC], {0: destinations}


def configure(ctrl, graph):
    groups = (entry for u in range(graph.n) for entry in rules(graph, u))
    for group, (match, replicas) in enumerate(groups):
        ctrl.add_multinode_mc_grp(group, [list(replicas.values()), list(replicas)])
        ctrl.table_add("mcast_lookup_tab", KEYS, match, "mcast_action", ["mgrp1"], [group])
