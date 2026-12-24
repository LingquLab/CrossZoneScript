# 512-byte SDMA hardware profiling

P0 is read-only capability and artifact discovery on the two authorized SSH
ports. Save raw help/version/permission/device evidence in an independent run
directory. An advertised option is not evidence that Ascend950DT supports it
or that a hardware table was collected. Report actual columns only after P1.

P1 must reuse hash-verified historical binaries and fully validate their data
and queue outcomes. Gate each device launch with same-snapshot all-card process
and HBM evidence; use only the selected idle card. Keep profiler-on timings
separate from uninstrumented throughput. Attribute the main steady kernel using
its hardware task/stream/name window, excluding prewarm and setup/readback.

Separate AIV PMU pipe activity, STARS scheduling/SQ occupancy and SDMA execution
or engine-busy counters. Missing instrumentation is an observation boundary,
not a zero utilization value. AIV software waits cannot prove SDMA saturation,
and an option or table name alone cannot establish a hardware bottleneck.

No production code edits, profiler installation, device reset, global tracing
on busy devices, or changes to other workloads are authorized. Queue the later
ablation delivery after this collection; report once when the joint archive is
complete or a source/contract/privilege blocker cannot be resolved locally.

On this installed msprof, `--export=on` selects offline analysis rather than
application collection. Never combine it with `--application` as a collection
switch: the tool can reject a nonexistent output directory without launching
the app. Preserve that receipt, prove no app artifacts exist, collect into a new
case directory without export, then export the resulting PROF directory offline.
An export failure after a successful app must not trigger an application replay.

Authorized SSH ports may expose the same retained workspace. Namespace P0 raw
logs and receipts by port as well as archive name, so parallel read-only probes
cannot overwrite one another's device snapshots. P1 runs only on port 31537
and has independent case directories and per-launch gates.

Exported op summaries can omit a main kernel whose PMU row is retained. Join
the exact kernel metadata to PMU by task and stream, and preserve missing HWTS
boundaries explicitly. A partial SDMA trace, unidentified engines and absent
packet sizes cannot establish engine busy time or SQ occupancy. Do not label
the complement of overlapping pipe activity counters as pipeline wait.

Historical Host programs have different evidence formats. Inspect retained
stdout and raw layouts before launching a different binary family; a result
JSON expected by the rr32 validator is not a generic Host interface.
The generic 128-byte raw row begins with status then worker ID; rr32 uses a
different layout. Check every row against retained multiworker evidence before
using a new parser to qualify a device capture.
