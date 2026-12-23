# FRANCIS

FRANCIS experiments study clock synchronization and recovery after a link failure.
The Tofino programs emulate 15 logical switches in one pipeline. The LinuxPTP
baseline uses one network namespace per node.

| Experiment | Entry point | Observation method |
| --- | --- | --- |
| BF-SDE software model on a CPU | [p4/model/main.p4](p4/model/main.p4) | tcpdump on virtual Ethernet interfaces |
| Physical Tofino switch | [p4/hardware/main.p4](p4/hardware/main.p4) | BFRT ingress digests with MAC loopback |
| LinuxPTP baseline | [ptp/setup.py](ptp/setup.py) | Ethernet Announce packets and a host link-down timestamp |

The P4 builds share the [parser and ingress logic](p4/common).
They have different egress schedules, port assignments and packet generators.
The hardware entry point defines `FRANCIS_HARDWARE` before including the shared files.

## Start offline

Run commands from this directory with Python 3.9 or newer. Tests and digest CSV
analysis use the standard library. Scapy is needed to read pcaps or generate packets.

    python3 -m unittest discover -s tests -v
    python3 -m ctrl.run --help
    python3 -m ctrl.timing tests/example.csv
    python3 -m ctrl.timing tests/example.csv --estimate

The [synthetic example](tests/example.csv) has a first fast event at 62 µs.
The last fast and slow events arrive 7 µs and 239 µs after that event.
The actual failure time is unknown. See [timing and interpretation](docs/timing.md).

## Prepare a Tofino experiment

Use a dedicated test environment. The controller changes ports, registers,
match-action tables, multicast groups and packet generator state.

1. Activate BF-SDE with its matching Python interpreter, BFRT gRPC bindings,
   Thrift and multicast RPC bindings. Set `SDE_INSTALL` or `SDE` if the bindings
   are outside the normal import path. Install Scapy with
   `python3 -m pip install -r requirements.txt`.
2. Compile the matching `main.p4` using your SDE's Tofino P4-16 build process.
   Keep the directory structure so relative includes resolve. Architecture
   headers come from the SDE. Source annotations reference compiler 9.9.1.
3. Use a fresh pipeline with switchd for **each run**. The controller binds
   the loaded pipeline on device 0 through BFRT at localhost port 50052 and
   multicast Thrift at localhost port 9090. It assumes clean state and leaves
   port and table settings in place.
4. Choose the matching target below. Each run needs a new output directory.
   Keep settings.json with the raw capture.

### Software model

Start the BF-SDE Tofino model with [topo.json](p4/model/topo.json) as its port
map. Create the corresponding veth pairs using your SDE tools. Data ports use
veth0 through veth41, recirculation uses 54/55, and CPU port 64 uses 250/251.
Then compile and load the P4 program located at `./p4/model/main.p4`.
The controller needs tcpdump and permission to capture on the data interfaces.

    python3 -m ctrl.run model --phase 2 --output runs/model-01
    python3 -m ctrl.timing runs/model-01

The controller uses host pcap time. The detection generator uses a 40,000×
time multiplier. The old 20-node topology is available for offline inspection
only because its 64 data ports overlap reserved ports 54 and 55.

### Hardware
The P4 implementation for physical Tofino switches is located at ./p4/hardware/main.p4. First, compile the P4 program and load it onto the Tofino switch using BF-SDE.

Before starting the controller, configure ports 0–41 and 54–55 to operate at 10 Gb/s with forward error correction (FEC) disabled. The controller enables near-end MAC loopback on these ports to emulate connections between logical switches within a single physical switch. Ports 54 and 55 are reserved for recirculation, while port 68 is used for packet generation.

Run the following commands from the repository root to execute a hardware experiment and analyze the collected digests.

```
python3 -m ctrl.run hardware --phase 2 --bandwidth 100 --trial 1 --output runs/hw-01
python3 -m ctrl.timing runs/hw-01/digests.csv
```

The controller collects BFRT digests from all logical switches for 0.1 seconds by default. The following options allow you to customize the experiment.
- --seconds specifies the duration of digest collection in seconds.
- --monitor specifies a comma-separated list of logical switch IDs to monitor. For example, --monitor 0,3,7 collects digests only from switches 0, 3, and 7.
- --bandwidth specifies the bandwidth allocated to algorithm-generated traffic in Mb/s by adjusting the packet generation interval. The physical port speed remains at 10 Gb/s.

### Experiment controls

| Phase | Behavior |
| --- | --- |
| 0 | Initial tree with no link removed |
| 1 | Remove a tree edge and observe fast recovery |
| 2 | Also enable the periodic slow reconstruction generator |

The model removes link 4–2 and hardware removes 0–7 before packet generation.
Both retain the original parent state. The trial number seeds the order of
the four slow-tree roots. The targets use different topologies and timers.
Compare their raw times only after accounting for these differences.

See [LinuxPTP](ptp/README.md) for the Linux experiment.

## License

See [LICENSE](LICENSE). Obtain BF-SDE separately. Vendor architecture files
and experimental captures are excluded from this repository.
