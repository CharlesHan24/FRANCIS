# LinuxPTP experiment

Run on an isolated Linux test host with iproute2, LinuxPTP, chrt, tcpdump and
Python 3.9+. Use root privileges for setup and capture. The experiment uses
real-time scheduling and software timestamps. Network namespaces share the
host system clock. Avoid hosts running other clock services or workloads.

From the repository root, create the topology and run a trial.

    sudo python3 -m ptp.setup --build 1 --output runs/ptp-01

The experiment creates ns0 through ns14 and 21 veth pairs. Each namespace runs
ptp4l over Ethernet with software timestamping. Node 0 uses priority1 100.
Other nodes use 128. Both configuration files set logAnnounceInterval to −8.
The runner disables both ends of link 0–3 (veth0 and veth9), records host
time in down_ts.txt, then stops its own processes and restores the interfaces.
The timing jitter for the trial schedule is repeatable with `--seed`.

Reuse the namespaces for another run, then remove the experiment namespaces.

    sudo python3 -m ptp.setup --build 0 --output runs/ptp-02
    sudo python3 -m ptp.setup --build 2

Replay a capture with Scapy installed. Replay does not require live interfaces.

    python3 -m ptp.ptp_header runs/ptp-01 > results.csv

Each row gives the start of the final uninterrupted sequence of at least two
matching post-failure Announce messages on a port, in microseconds relative
to down_ts.txt. The comparison uses grandmaster priorities, clock quality,
identity and steps removed. A blank means insufficient evidence. This measures
Announce stability. It cannot establish that the clocks have synchronized.
