"""Program the six tree slots, packet classification, and egress queue tables."""

from itertools import product
from .timing import SYNC, ACK, DETECTION, RECIRC, ALGO_SYNC, FAST, SLOW, PING

PKTGEN_PORT = 68
RECIRC_PORT = 54
CPU_PORT = 64
TREE_COUNT = 6


def registers(ctrl, graph, roots, failed_node):
    """Assume a fresh pipeline for registers that start at zero."""
    n = graph.n
    for name, values in [
        ("treeson_port", graph.children),
        ("father", graph.parent + [-1] * (n * (TREE_COUNT - 1))),
    ]:
        field = f"SwitchIngress.{name}.f1" if graph.hardware else "f1"
        for index, value in enumerate(values):
            ctrl.insert_entry(name, index, field, value)
    for tree, node in product(range(TREE_COUNT), range(n)):
        ctrl.table_add(
            "treeson_port_read_newtree_tab",
            ["hdr.pld.tree_id", "hdr.pld.self_id"],
            [tree, node],
            "treeson_port_read_action_wrap",
            ["index"],
            [tree * n + node],
        )

    field = "SwitchIngress.comb_ignore_is_root.f1" if graph.hardware else "f1"
    for node in range(n):
        ctrl.insert_entry("comb_ignore_is_root", node, field, 3 if node == 0 else 1)
    if failed_node is not None:
        ctrl.insert_entry("depth", n + failed_node, "SwitchIngress.depth.f1", 1)
    for tree, node in enumerate(roots, 2):
        ctrl.insert_entry("depth", tree * n + node, "SwitchIngress.depth.f1", 1)
    for node in range(n):
        if node not in roots:
            ctrl.insert_entry("global_min_depth", node, "SwitchIngress.global_min_depth.f1", 0x70)
    for node in range(n):
        ctrl.insert_entry(
            "global_argmin_depth", node, "SwitchIngress.global_argmin_depth.f1", node
        )


def ingress(ctrl, graph, roots, monitor=None):
    n = graph.n
    root_id = {node: tree for tree, node in enumerate(roots, 2)}
    keys = ["hdr.msg_type.type", "ig_intr_md.ingress_port", "hdr.pld.tree_id", "hdr.pld.self_id"]
    fields = ["slow_recons_root", "neighbor_cnt", "ig_port_pow_2", "index"]

    def classify(kind, port, tree, node, bit):
        match_node = bit == 0
        data = [
            root_id.get(node, 0),
            len(graph.edge[node]) + int(graph.hardware),
            bit,
            tree * n + node,
        ]
        names = fields
        action = "init_ping_info_action"
        if kind not in (DETECTION, PING):
            action = "init_basic_info_action"
            names = ["self_id"] + fields
            data = [node] + data
            if graph.hardware:
                enabled = kind in (SYNC, FAST, SLOW) and (monitor is None or node in monitor)
                names.append("digest_type")
                data.append(int(enabled))
        ctrl.table_add(
            "init_basic_info_tab",
            keys,
            [kind, port, tree, node if match_node else 0],
            action,
            names,
            data,
            is_ternary=True,
            ternary_mask_list=[-1, 255, -1, 255 if match_node else 0],
        )

    for kind, tree, node in product((DETECTION, PING, RECIRC), range(TREE_COUNT), range(n)):
        port = RECIRC_PORT + 1 if kind == RECIRC else PKTGEN_PORT
        classify(kind, port, tree, node, 0)
    for kind, node in product((SYNC, ACK, ALGO_SYNC, FAST, SLOW), range(n)):
        for i, peer in enumerate(graph.edge[node]):
            for tree in range(TREE_COUNT):
                classify(kind, graph.ingress(node, peer), tree, node, 1 << i)

    ctrl.table_add(
        "algo_fast_non_root_tab",
        ["hdr.msg_type.type"],
        [DETECTION],
        "algo_fast_non_root_action",
        [],
        [],
    )
    last_round = 10 if graph.hardware else 11
    for step, node in product(range(4), range(n)):
        ctrl.table_add(
            "phase_12_launch_next_round_tab",
            [
                "hdr.msg_type.type",
                "hdr.recirc_msg.recirc_idx",
                "hdr.pld.self_id",
                "hdr.pld.round_id",
            ],
            [ALGO_SYNC if step == 0 else RECIRC, max(step - 1, 0), node, [0, last_round]],
            "phase_12_launch_next_round_action",
            ["to_recirc", "recirc_idx", "recirc_tree_id", "to_ack"],
            [int(step < 3), step, (step + 2) * n + node, int(step == 3)],
        )


def egress(ctrl, graph):
    arrays = [("queue_list1", 0), ("queue_list2", 0)]
    if graph.hardware:
        arrays.insert(0, ("store_sync_round_id", 64))
    for name, initial in arrays:
        for port in range(64):
            ctrl.insert_entry(name, port, f"SwitchEgress.{name}.f1", initial)

    for i in range(4):
        ctrl.table_add(
            "lookup_pow2_recirc_idx",
            ["hdr.recirc_msg.recirc_idx"],
            [i],
            "lookup_pow2_recirc_idx_action",
            ["pow2_result", "recirc_idx"],
            [1 << i, i],
        )
    for waiting in range(1, 16):
        # The original lookup_lowbit action selects the highest occupied bit.
        ctrl.table_add(
            "lookup_lowbit_tab",
            ["eg_md.waiting_list"],
            [waiting],
            "lookup_lowbit_action",
            ["lowbit"],
            [waiting.bit_length() - 1],
        )
    for bit in reversed(range(32)):
        mask = 1 << bit
        ctrl.table_add(
            "comp_last_timestamp_tab",
            ["eg_md.last_timestamp", "eg_intr_md_from_prsr.global_tstamp", "$MATCH_PRIORITY"],
            [0, mask, bit],
            "comp_last_timestamp_action",
            ["comp_last_timestamp_flag"],
            [1],
            is_ternary=True,
            ternary_mask_list=[mask, mask, -1],
        )
    for i in range(4):
        ctrl.table_add(
            "retrans_slow_recons_msg_tab",
            ["hdr.msg_type.type", "eg_md.index"],
            [PING, i],
            "retrans_slow_recons_msg_action",
            ["tree_id"],
            [i + 2],
            is_ternary=True,
            ternary_mask_list=[-1, 3],
        )

    port_key = "eg_md.egress_port" if graph.hardware else "eg_intr_md.egress_port"
    for node, peers in enumerate(graph.edge):
        for i, peer in enumerate(peers):
            names, values = ["self_id"], [node]
            if graph.hardware:
                names.extend(["peer_id", "peer_port", "count_incre"])
                values.extend([peer, graph.ingress(node, peer), len(peers) + 1 if i == 0 else 0])
            ctrl.table_add(
                "egress_self_id_tab",
                [port_key],
                [graph.egress(node, peer)],
                "egress_self_id_get_action",
                names,
                values,
            )
    if graph.hardware:
        for port in (RECIRC_PORT + 1, RECIRC_PORT, CPU_PORT):
            ctrl.table_add("egress_self_id_tab", [port_key], [port], "NoAction", [], [])
