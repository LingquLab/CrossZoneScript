# Independent 512 B SQE ablation runner, EE1017 revision

The delivered 20-file SHA256 manifest is immutable. Preserve the original
benchmark sibling directories; adapt only the separate Host and orchestration.
Compile warm.cpp as its own AIV ELF and kernel.cpp plus the unchanged clock
calibrator as a second ELF. The main ABI is 56 bytes with mode at offset 52.

Require sealed completion of the profiling phase and a fresh card-1 idle gate
before compiling. Each calibration and benchmark launch has its own gate,
process, queues and receipts. Never replay an unknown or failed launch. Busy
cards wait at least 300 seconds; no external job is stopped or reset.

This revision uses a new `ablation-512b-31537-29efe5e8` directory. Keep the
previous failed `ablation-512b-31537-6f215dc4` archive untouched. On the target
host, run the delivered check_elf.py against the final ELF including clock,
preserve its output, sections, symbols and hash, require ABI 32/56/16, static
shared memory at most 262144 bytes and dynamic launch bytes zero. An unknown
format or failed check stops all device launches. Also require the actual old
ELF to fail the same resource check as a negative control. Recheck the loaded
binary hash and checker evidence before every calibration or benchmark launch.

After fresh calibration, FIRST launches only m0-w32-b512-s1-n1-d0-r1 and requires
all data, queue, timing and cleanup checks. MATRIX requires its validated marker,
reuses its successful receipt without launching it again, then completes the
remaining 39 independent cases. The final sample count is exactly 40.

An SSH or bridge failure does not prove its child runner stopped. Inspect live
processes and receipts before resuming; let an existing runner finish without
replaying its matrix. Seal artifact hashes after that process exits and closes
its log. Preserve its original in-run provenance and add a final sealed index
so the final stdout line cannot invalidate a hash of a still-open log.

Warm all 32 channels with Pages, synchronize and validate. A3/M2 require a
32-block prepare launch, immediate synchronization, unchanged workspace and
requests, and CheckPrep over the whole arena before launching the main kernel.
All modes zero the full 3313664-byte arena. Preserve tickets and images after
the main kernel, validate all payload/guard/source bytes, requests, CommArgs,
queue state, inactive samples and successful cleanup before exporting samples.

Run 10 configurations twice in reversed group order, off/on then on/off, for
40 independent processes. Use same-ELF B0 baselines and the delivered paired
summary. Record raw ticks, calibration fit, events and wall time including
allocation, validation and cleanup. A3 is only a software doorbell interval;
M2 build includes GM-image load and synchronization, plus separate preparation.

Inspect A2 and B0 disassembly before interpreting a latency difference. Preserve
compiler commands, dependencies, symbols, stack flags and UB resource evidence;
M1 at 8 workers requires a 64 KiB primary UB buffer per worker.

Compiler dependency files retain `../` for sibling benchmark includes. Resolve
dependency paths before comparing them with frozen inputs. A post-build audit
failure must reuse successful build receipts and unchanged binaries; it does
not authorize recompilation or a device launch.

Capture long-lived runner stdout/stderr into retained remote files. If a pipe
breaks between gated launches, preserve its stop record and prove every prior
launch has a successful receipt and valid raw output before authorizing only
the missing launch; never infer device failure or replay completed samples.

The previous frozen build was rejected before main execution: runtime reported
static shared memory 328256 bytes against a 262144-byte limit (EE1017, outer
107000). Check final ELF resource declarations across all inlined mode/diag
paths; a single M1 buffer estimate of 64 KiB and passing Host models do not
qualify the combined kernel. Keep this failure sealed and require a revised
frozen delivery before further device launches.
