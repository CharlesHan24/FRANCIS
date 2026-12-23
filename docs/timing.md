# Interpreting recovery observations

A hardware digest contains a 48-bit ingress timestamp (treated as nanoseconds),
logical switch ID, incoming message type, round, tree and ingress port.
The controller saves these fields in receive order. The reader handles
out-of-order arrivals and counter wrap for captures shorter than half the
counter period. Model pcaps use host timestamps in a separate clock domain.

| Field prefix | Start | End |
| --- | --- | --- |
| first_event_to_last | Earliest recorded event | Last observed fast (type 5) or slow (type 6) event |
| first_fast_to_last | Earliest recorded fast event | Same endpoints |
| estimated_failure_to_last | Hypothetical failure before the first fast event | Same endpoints |

All durations are in microseconds. Missing or inverted intervals produce null.
The last observed packet alone cannot establish network-wide convergence.
Capture loss, node filtering and a short capture window can change both ends.

## Detection model

The [ingress program](../p4/common/francis_clock_ingress.p4) initiates fast
recovery when the message-ID gap reaches three. The failed edge is already
absent at startup. The digest contains no physical failure or detection
timestamp. The first fast packet is observed downstream of the decision.

The optional `--estimate` calculation assumes equally spaced syncs with period
T = 50 µs, a failure between the last good sync and the next scheduled sync,
and the first observed fast event as a proxy for detection.

* Detection is 3T = 150 µs after the **last successful sync** under that model.
* If the failure occurs x µs after that sync, the wait is 150 − x µs.
  For 0 ≤ x ≤ 50, this gives 100–150 µs. A uniform phase has mean 125 µs.
* Add this range once to the interval **from the first fast event** to each
  endpoint. Both intervals use the same phase assumption. No random draw is
  made. This range represents possible phases under the model.

A 50 µs timer does not establish a 50 µs gap between successive batches.
Hardware app 2 uses a one-shot trigger with three batches and inter-packet
jitter. Some saved traces showed sync groups near 0, 25 and 50 µs. The
modeled interval cannot be inferred from those groups. For a direct measurement,
record a failure marker and a completion marker in the same clock domain.
Verify the actual packet cadence on the target.

