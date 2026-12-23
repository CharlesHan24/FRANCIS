"""BF-SDE dependencies are loaded only for live runs."""

from contextlib import ExitStack, contextmanager
import os
from pathlib import Path
from queue import Empty
import sys
import time

from .tables import PKTGEN_PORT, RECIRC_PORT
from .timing import Digest, DETECTION, PING, SYNC_NS


def load_sde():
    install = os.environ.get("SDE_INSTALL")
    if not install and "SDE" in os.environ:
        install = str(Path(os.environ["SDE"]) / "install")
    if install:
        version = "python%d.%d" % sys.version_info[:2]
        site = Path(install) / "lib" / version / "site-packages"
        for path in (site, site / "tofino", site / "tofino" / "bfrt_grpc"):
            if path.is_dir():
                sys.path.append(str(path))


def port_bitmap(ports):
    bitmap = bytearray(36)
    for port in ports:
        bit = 72 * (port >> 7) + (port & 127)
        bitmap[bit // 8] |= 1 << (bit % 8)
    return bytes(bitmap)


class Controller:
    def __init__(self, gc, client, mc, session):
        self.gc = gc
        self.client = client
        self.mc = mc
        self.session = session
        self.target = gc.Target(device_id=0, pipe_id=0xFFFF)
        self.info = client.bfrt_info_get(p4_name=None)
        client.bind_pipeline_config(p4_name=self.info.p4_name)

    def table_add(
        self, name, keys, values, action, fields, data, is_ternary=False, ternary_mask_list=None
    ):
        gc = self.gc
        table = self.info.table_get(name)
        match = []
        for i, (key, value) in enumerate(zip(keys, values)):
            if is_ternary and ternary_mask_list[i] != -1:
                item = gc.KeyTuple(name=key, value=value, mask=ternary_mask_list[i])
            elif isinstance(value, list):
                item = gc.KeyTuple(name=key, low=value[0], high=value[1])
            else:
                item = gc.KeyTuple(name=key, value=value)
            match.append(item)
        args = [gc.DataTuple(name=k, val=v) for k, v in zip(fields, data)]
        table.entry_add(
            self.target, [table.make_key(match)], [table.make_data(args, action_name=action)]
        )

    def insert_entry(self, name, index, field, value):
        table = self.info.table_get(name)
        key = table.make_key([self.gc.KeyTuple("$REGISTER_INDEX", index)])
        data = table.make_data([self.gc.DataTuple(field, value)])
        table.entry_add(self.target, [key], [data])

    def add_multinode_mc_grp(self, gid, replicas):
        group = self.mc.mc_mgrp_create(self.session, 0, gid)
        for ports, rid in zip(*replicas):
            node = self.mc.mc_node_create(self.session, 0, rid, port_bitmap(ports), bytes(32))
            self.mc.mc_associate_node(self.session, 0, group, node, 0, 0)
        self.mc.mc_complete_operations(self.session)

    def ports(self, graph):
        gc = self.gc
        table = self.info.table_get("$PORT")
        operation = table.entry_mod if graph.hardware else table.entry_add
        fields = [
            gc.DataTuple("$SPEED", str_val="BF_SPEED_10G"),
            gc.DataTuple("$FEC", str_val="BF_FEC_TYP_NONE"),
            gc.DataTuple("$PORT_ENABLE", bool_val=True),
        ]
        if graph.hardware:
            fields.append(gc.DataTuple("$LOOPBACK_MODE", str_val="BF_LPBK_MAC_NEAR"))
        for port in (*range(graph.m), RECIRC_PORT, RECIRC_PORT + 1):
            key = table.make_key([gc.KeyTuple("$DEV_PORT", port)])
            operation(self.target, [key], [table.make_data(fields)])

    def digests(self, seconds):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            try:
                batch = self.client.digest_get(
                    timeout=min(0.05, max(0.001, deadline - time.monotonic()))
                )
            except Empty:
                continue
            except RuntimeError as error:
                if "digest list not received" not in str(error).lower():
                    raise
                continue
            if batch is not None:
                for record in batch.data:
                    yield Digest(*(int.from_bytes(f.stream, "big") for f in record.fields))


@contextmanager
def connect():
    load_sde()
    from bfrt_grpc import client as gc
    import mc_pd_rpc.mc as multicast
    from thrift.protocol import TBinaryProtocol, TMultiplexedProtocol
    from thrift.transport import TSocket, TTransport

    with ExitStack() as cleanup:
        transport = TTransport.TBufferedTransport(TSocket.TSocket("localhost", 9090))
        transport.open()
        cleanup.callback(transport.close)
        protocol = TBinaryProtocol.TBinaryProtocol(transport)
        mc = multicast.Client(TMultiplexedProtocol.TMultiplexedProtocol(protocol, "mc"))
        session = mc.mc_create_session()
        cleanup.callback(mc.mc_destroy_session, session)
        client = gc.ClientInterface(grpc_addr="localhost:50052", client_id=0, device_id=0)
        if hasattr(client, "tear_down_stream"):
            cleanup.callback(client.tear_down_stream)
        yield Controller(gc, client, mc, session)


def packet():
    from scapy.all import Ether, IP

    frame = Ether(dst="00:01:02:03:04:05", src="00:06:07:08:09:0a") / IP(
        src="192.168.0.1", dst="192.168.0.2", proto=253
    )
    return bytes(frame / (b"D" * (64 - len(frame))))


class Generator:
    """Configure disabled apps first. Disable every started app on exit."""

    def __init__(self, ctrl, graph, bandwidth):
        self.gc = gc = ctrl.gc
        self.target = ctrl.target
        self.apps = ctrl.info.table_get("app_cfg")
        self.actions = {}
        ports = ctrl.info.table_get("port_cfg")
        buffers = ctrl.info.table_get("pkt_buffer")
        payload = packet()
        ports.entry_mod(
            self.target,
            [ports.make_key([gc.KeyTuple("dev_port", PKTGEN_PORT)])],
            [ports.make_data([gc.DataTuple("pktgen_enable", bool_val=True)])],
        )
        key = buffers.make_key(
            [gc.KeyTuple("pkt_buffer_offset", 0), gc.KeyTuple("pkt_buffer_size", len(payload))]
        )
        buffers.entry_mod(
            self.target, [key], [buffers.make_data([gc.DataTuple("buffer", bytearray(payload))])]
        )
        if graph.hardware:
            self.configure(PING, 512000 // bandwidth, 1, 1)
            self.configure(DETECTION, SYNC_NS, 3, graph.n, one_shot=True)
        else:
            scale = 40000
            self.configure(PING, 1260 * scale * 30, 1, 1)
            self.configure(DETECTION, SYNC_NS * scale, 1, graph.n)

    def key(self, app):
        return self.apps.make_key([self.gc.KeyTuple("app_id", app)])

    def configure(self, app, period, batches, packets, one_shot=False):
        self.actions[app] = "trigger_timer_one_shot" if one_shot else "trigger_timer_periodic"
        fields = dict(
            timer_nanosec=period,
            pkt_len=64,
            pkt_buffer_offset=0,
            pipe_local_source_port=PKTGEN_PORT,
            batch_count_cfg=batches - 1,
            packets_per_batch_cfg=packets - 1,
            ibg=1,
            ibg_jitter=0,
            ipg=1000,
            ipg_jitter=500,
            batch_counter=0,
            pkt_counter=0,
            trigger_counter=0,
        )
        data = [self.gc.DataTuple(k, v) for k, v in fields.items()]
        data += [
            self.gc.DataTuple(k, bool_val=False) for k in ("increment_source_port", "app_enable")
        ]
        self.update(app, data)

    def update(self, app, fields):
        data = self.apps.make_data(fields, self.actions[app])
        self.apps.entry_mod(self.target, [self.key(app)], [data])

    @contextmanager
    def running(self, app):
        self.update(app, [self.gc.DataTuple("app_enable", bool_val=True)])
        try:
            yield
        finally:
            self.update(app, [self.gc.DataTuple("app_enable", bool_val=False)])

    def wait(self, app, count):
        deadline = time.monotonic() + 100
        while time.monotonic() < deadline:
            response = self.apps.entry_get(self.target, [self.key(app)])
            if next(response)[0].to_dict()["trigger_counter"] >= count:
                return
            time.sleep(0.1)
        raise TimeoutError(f"Packet generator {app} did not reach {count} triggers")
