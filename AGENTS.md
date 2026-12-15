# Session script instructions

Git Author and Committer must be `SilentEmotion <837848415@qq.com>`; verify both before committing. Do not overwrite unrelated local changes.

## Profiling policy — explicit user instruction, 2026-12-15

- Only global Rank0 may allocate native profiling timers, export profiling CSV/JSON, or send profiling to the green PC by default.
- Never automatically gather all ranks' profiling, merge cross-rank timelines, or archive multiple ranks' profiling inside a general log bundle.
- All-rank correctness and ordinary numeric performance statistics are allowed. They do not authorize profiling collection.
- Users collect raw data from target servers themselves. Do not automatically pull raw data or delete target-server originals unless separately instructed.
- Historical all-rank collectors are disabled. Do not bypass the disabled entries or reuse their earlier pinned revisions for new collection.
- `profile_rank0_policy.apply` enforces Rank0-only generated workers/controllers; `rank0_profile_collector.collect` copies exactly one Rank0 ZIP without merging. Use these for future profiling work.
