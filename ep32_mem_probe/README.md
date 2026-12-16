# EP32 MEM destination comparison

This experiment joins 32 ranks on four 8-card hosts. It tests whether the
destination-dependent latency observed in the EP16 MEM probe persists at EP32.
It measures a single sender (rank 0), one active AIV worker, 12 rows of 5120 B,
using the same double-buffer MTE implementation and 60 KiB per destination as
the EP16 single-sender control. All 32 ranks participate in HCCL setup,
TileXR clock calibration, aligned release, and payload verification.

Targets 8/12, 16/20 and 24/28 compare local cards 0/4 on all three receiving hosts.
BS64/TopK6 route inversion uses world size 32; its 12 rows per peer are checked
against the complete token routing. This is a destination-latency diagnostic,
not the bandwidth of 32 simultaneously active senders or an EP32 URMA test.

The source HCCL mapping and extension are the tested DeepGEMM revision
45eeffdc144a182250ca12b277b474cebe62fed2. The MEM helper accepts a route type,
and the new device route inverse uses world size 32. CPU-built native ACL launch calls match
the API used by DeepJIT; `SymmBuffer` supplies 32 actual peer pointers.
The original EP16 branch is unchanged.

Each destination has 2 warmups, 5 measured rounds and 1 detailed profile.
TileXR 0.3.0 calibrates each round with its default 128 samples/32 warmups,
15-second timeout, no drift correction, and a 200 ms common release lead.
Missed deadlines, incomplete timing records and payload differences reject a round.
Save raw ticks, calibration metadata, incremental samples, profile traces and
shutdown checkpoints. Only successful rank exits and owned-process cleanup make
the complete run pass. Do not install the earlier signal observer.
