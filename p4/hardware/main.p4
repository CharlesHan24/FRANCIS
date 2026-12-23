#define FRANCIS_HARDWARE 1
#include "../common/francis_clock_ingress.p4"
#include "francis_clock_egress.p4"

Pipeline(SwitchIngressParser(),
         SwitchIngress(),
         SwitchIngressDeparser(),
         SwitchEgressParser(),
         SwitchEgress(),
         SwitchEgressDeparser()) pipe;

Switch(pipe) main;
