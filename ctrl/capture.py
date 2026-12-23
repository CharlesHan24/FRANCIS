"""Capture only the interfaces of this experiment and reap our own children."""

from contextlib import contextmanager, ExitStack
import os
import time
from select import select
from subprocess import Popen, PIPE, TimeoutExpired


def stop(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except TimeoutExpired:
            process.kill()
            process.wait()


@contextmanager
def capture(output, interfaces):
    with ExitStack() as stack:
        processes = []
        for prefix, iface in interfaces:
            path = output / f"{iface}.pcap"
            # Open before tcpdump drops privileges and refuse to overwrite a capture.
            with path.open("xb") as output_file:
                proc = Popen(
                    [*prefix, "tcpdump", "-U", "-i", iface, "-w", "-"],
                    stdout=output_file,
                    stderr=PIPE,
                    env={**os.environ, "LC_ALL": "C"},
                )
            stack.callback(proc.stderr.close)
            stack.callback(stop, proc)
            processes.append(proc)
        for proc in processes:
            deadline = time.monotonic() + 10
            messages = b""
            while b"listening on" not in messages:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not select([proc.stderr], [], [], remaining)[0]:
                    raise TimeoutError(f"tcpdump did not start: {proc.args}")
                chunk = os.read(proc.stderr.fileno(), 4096)
                if not chunk:
                    raise RuntimeError(f"tcpdump startup: {messages.decode(errors='replace')}")
                messages += chunk
        yield
        for proc in processes:
            if proc.poll() is not None:
                raise RuntimeError(f"Capture exited early: {proc.args}")


def model_events(folder):
    from scapy.all import IP, PcapReader

    paths = sorted(folder.glob("veth*.pcap"))
    if not paths:
        raise ValueError(f"No veth captures under {folder}")
    for path in paths:
        with PcapReader(str(path)) as packets:
            for packet in packets:
                if IP in packet and packet[IP].proto == 253:
                    payload = bytes(packet[IP].payload)
                    if payload:
                        yield int(packet.time * 1_000_000_000), payload[0]
