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
