# Validated bf98 workspace diagnostic driver

This directory preserves the workspace-first capture driver used by task `ep16-host79-bf98-stage-capture32-workspace/1`, native/test pin `bf98b50c4651985f9cba6137ccf4fbda20f3438f`, ON wheel `5384dff2688b79875326d4a041d52a9a3cb7e42706caa1838fde849ca314690a`. The exact template commit and source/derived file hashes are in derived-manifest.json. Same-pin ST dependencies are retained. The capture root is guarded against replay; do not rerun this completed capture.

Capture accepted 48 parsed +48 raw, 16ranks×3, 2688 core records, strict correctness and post-idle. The offline helper describes the completed CPU-only export; its output directory is guarded against overwrite. It was dispatched inline after capture. No new clock model or external profiler; measurements are same-core envelopes/overlapping counters at assumed1GHz, not aligned kernel Mean or a global critical path.

See ../reports/ep16-smooth-stage-profile-bf98-report.md for results and remote artifact hashes. Formal OFF00c and all other experiment queues remain untouched. This is final Git delivery of already validated workspace scripts, not authorization to replay them.
