# issue32 test harness

Deploy to a new independent directory after the completed rr32 archive is verified.
The delivered five probe files stay byte-identical and in their own namespace.
Reuse the verified rr32 ELF only for `rr32_warm`; build the issue32 and clock
entries in a separate pure AIV ELF, with a C++14 registered-launch Host.

Run CAL, S1, S2 and S3 sequentially. Only card 1 on port 31537 is eligible.
Each launch retains one all-eight-card inventory with processes, HBM, timestamps,
probe return code and raw-output digests. Busy or indeterminate card 1 defers the
case by 300 seconds. A command receipt without an exit receipt blocks replay;
any failure stops subsequent device cases. Successful cases are revalidated and
reused, including the S1/S2 overlap, giving 60 unique formal runs.

Calibration uses six fresh-process event/raw-counter measurements and an affine
fit, preserving residuals and all observations. This is an empirical conversion,
not an official counter-frequency contract. First-wave and end-to-end values are
wall spans; summed per-worker intervals are used only for weighted cost metrics.
Diagnostic on/off order is reversed in the second pair. Two pairs do not define
latency percentiles or prove physical SDMA saturation.

Lessons: keep warm/main contracts and ELFs separate; do not replace an already
validated workload's sources when adding a new probe. Export only active result
records to the original parser after full payload, guards, source, request,
workspace, queues, inactive slots, cleanup and exit checks pass. Preserve full
32-slot raw data independently, including failures. No production files change.

Build validation must distinguish retained inputs from compiler dependencies.
issue32 directly uses batch.h/a5.h and does not include the public api.h wrapper;
requiring api.h in its dependency file falsely rejects a successful build.
Keep its original-byte digest in provenance, and require only actual includes
in compiler dependency checks. Recovery after this check must preserve the
successful binaries and logs; finish verification without recompiling.
