import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from ctrl import multicast, tables
from ctrl.topology import Topology
from ctrl.runtime import Controller, Generator, port_bitmap
from ctrl.timing import FAST, SLOW, SYNC, DETECTION, Digest


class TopologyTests(unittest.TestCase):
    def test_model_matches_veth_mapping(self):
        graph = Topology("model")
        mapping = Path(__file__).resolve().parents[1] / "p4/model/topo.json"
        links = {
            r["device_port"]: (r["veth1"], r["veth2"])
            for r in json.loads(mapping.read_text())["PortToVeth"]
        }
        self.assertEqual(set(links), set(range(42)) | {54, 55, 64})
        for node, peers in enumerate(graph.edge):
            for peer in peers:
                first, second = links[graph.ingress(node, peer)]
                self.assertEqual(links[graph.ingress(peer, node)], (second, first))
        self.assertEqual(links[54], (54, 55))

    def test_ptp_link_and_hardware_loopback(self):
        ptp = Topology("ptp")
        self.assertEqual((ptp.ingress(0, 3), ptp.ingress(3, 0)), (0, 9))
        hw = Topology("hardware")
        self.assertEqual(hw.egress(0, 3), hw.ingress(3, 0))
        self.assertNotEqual(hw.egress(0, 3), hw.ingress(0, 3))

    def test_failure_keeps_port_numbers(self):
        for target in ("model", "hardware"):
            g = Topology(target)
            before = [g.ingress(u, v) for u, row in enumerate(g.edge) for v in row]
            self.assertEqual(before, list(range(42)))
            u, v = g.failure
            g.fail_link()
            self.assertNotIn(v, g.edge[u])
            self.assertNotIn(u, g.edge[v])
            self.assertEqual(g.m, 42)
            for node, peers in enumerate(g.edge):
                self.assertLess(g.children[node], 1 << len(peers))
            matches = [tuple(key) for i in range(g.n) for key, _ in multicast.rules(g, i)]
            self.assertEqual(len(matches), len(set(matches)))

    def test_ingress_monitoring(self):
        ctrl = Mock()
        tables.ingress(ctrl, Topology("hardware"), [1, 9, 6, 14], {3})
        enabled = set()
        for call in ctrl.table_add.call_args_list:
            table, keys, values, action, names, data = call.args
            self.assertEqual(len(keys), len(values))
            self.assertEqual(len(names), len(data))
            if action == "init_basic_info_action" and data[-1]:
                enabled.add((data[0], values[0]))
        self.assertEqual(enabled, {(3, SYNC), (3, FAST), (3, SLOW)})

    def test_no_failure_has_only_slow_roots(self):
        ctrl = Mock()
        tables.registers(ctrl, Topology("hardware"), [1, 9, 6, 14], None)
        depth = [c.args[1] for c in ctrl.insert_entry.call_args_list if c.args[0] == "depth"]
        self.assertEqual(depth, [31, 54, 66, 89])


class RuntimeTests(unittest.TestCase):
    def test_bitmap(self):
        self.assertEqual(
            port_bitmap([0, 7, 8, 128]), b"\x81\x01" + bytes(7) + b"\x01" + bytes(26)
        )

    def test_digest_order_and_errors(self):
        ctrl = Controller(Mock(), Mock(), Mock(), 0)
        fields = [SimpleNamespace(stream=n.to_bytes(2, "big")) for n in (500, 7, 5, 1, 2, 4)]
        ctrl.client.digest_get.side_effect = [
            SimpleNamespace(data=[SimpleNamespace(fields=fields)]),
            RuntimeError("disconnected"),
        ]
        rows = ctrl.digests(10)
        self.assertEqual(next(rows), Digest(500, 7, 5, 1, 2, 4))
        with self.assertRaisesRegex(RuntimeError, "disconnected"):
            next(rows)

    @patch("ctrl.runtime.packet", return_value=bytes(64))
    def test_generator_disables_on_exception(self, _packet):
        for target, action in [
            ("hardware", "trigger_timer_one_shot"),
            ("model", "trigger_timer_periodic"),
        ]:
            ctrl = Mock()
            gen = Generator(ctrl, Topology(target), 10)
            with self.assertRaises(ValueError):
                with gen.running(DETECTION):
                    raise ValueError()
            ctrl.gc.DataTuple.assert_called_with("app_enable", bool_val=False)
            for call in gen.apps.make_data.call_args_list[-2:]:
                self.assertEqual(call.args[1], action)
