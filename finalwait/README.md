# Submit-all versus window-2 SDMA experiment

Use 31537 card 1 only. Keep 32 AIVs, 32 channels, 1600 data copies/channel,
4096-byte stride, reverse destinations, 128-SQE posts (127 data + marker),
13 posts and 1613 SQEs per channel, and 13 doorbells per channel identical.
Compare 512 and 1024 bytes. Use three pairs per size, alternating baseline/final
order by repetition, with a new process and fresh queues for every case.

The baseline reuses the verified issue32 Host/kernel binaries. The derived
variant retains Post, sampling/publication, ABI and payload validation. It
publishes all 13 waves before any completion read and calls BatchWait once
per channel on the last FIFO marker. Each of the 13 markers owns a distinct
128-byte source/destination pair until completion; Host verifies all 416 pairs,
their generations and reserved bytes. Do not reuse two marker slots without
retirement: a later generation could otherwise falsely satisfy an earlier copy.
UB uses the same two 128-SQE buffers as the baseline; MTE3 publication completes
before reuse. A depth-2049 SQ fits all 1613 SQEs while retaining an empty slot.

The contract's software window becomes 13 to validate the new posted/retired
accounting; software peak is not a physical inflight counter. The focused CPU
model checks all-posts-before-first-poll, FIFO marker identity, tail/task/generation
wrap and timeout, before any device case. The final Host allocates the larger
private marker workspace and verifies it after the measured kernel interval.

Recalibrate raw SYS_CNT against device events using six observations with an
intercept. Gate every launch with retained all-card process/HBM evidence. Busy
card 1 defers about 300 seconds; unknown effects or any failure stop later cases.
Report paired ratios and median/min/max for end-to-end, all-submitted, final wait,
payload GB/s and Mpps. Summed worker wait intervals are not elapsed wall time.
Historical archives remain immutable; no production source changes.

When the CPU-model linker lacks libasan, retain the linker log and qualify
coverage explicitly. Run both C++14 O0 and O2 assertion models instead; do not
claim sanitizer coverage or install system libraries as part of this experiment.

## Retained hardware result, 2026-12-23

All 12 cases passed the full payload/guard/request/queue checks. Each final-wait
case also verified all 416 independent marker pairs. Three paired repetitions
per size produced the following medians on card 1:

| Bytes | Mode | End-to-end us | All submitted us | Payload GB/s | Mpps |
|---:|---|---:|---:|---:|---:|
| 512 | Window 2 | 1012.08971 | 906.76897 | 25.90126 | 50.58840 |
| 512 | Final wait | 1013.32473 | 231.30682 | 25.86969 | 50.52674 |
| 1024 | Window 2 | 1120.97251 | 1004.31558 | 46.77082 | 45.67463 |
| 1024 | Final wait | 1124.36657 | 231.41682 | 46.62963 | 45.53675 |

Paired median end-to-end changes were +0.122% and +0.302%; bandwidth changes
were -0.122% and -0.301%. Earlier publication did not improve measured throughput
for this workload. Do not equate earlier all-submitted time with earlier data
completion. The derived kernel's weighted issue interval also increased by about
15%, so these results do not isolate the cost of the poll instruction alone.
This comparison preserves all 13 marker SQEs and doorbells per channel; it does
not evaluate reducing the workload to a single marker SQE.

Archive: the retained run root's `finalwait-31537-20261223` directory contains
`FINAL_WAIT_RESULTS.md`, `FINAL_WAIT_RESULTS.json`, `FINAL_WAIT_PROVENANCE.json`
and `CLOCK_CALIBRATION.json`, including per-case evidence and paired ratios.
