# Mixed-Pod m128 64P small-BS tests

Candidate groups are A32 (.53–.56), B32 (.65–.68), and C32 (.61–.64).
Scheduling chooses exactly two complete groups. `.58` is excluded.
A/B use existing `deepep_test_zzy`; C uses existing `deepep_test`.
SSH to `.53` uses port 2222; other nodes use port 22.

`prepare.py` reuses the SHA-verified m128 `409f609` world64 archive for
BS32/64/128 and its unchanged cache paths. It deploys only control scripts and
already built artifacts, verifies native source/cache hashes and compiler guards,
and imports the actual test module without NPU initialization. It does not
install packages, compile, create/start containers, reserve devices, or query
occupancy. Runtime must wait until at least two complete groups pass this phase.

The master host follows the selected rank order; selected groups are contiguous
32-rank blocks, each host contributes eight ranks, and Combine uses the same
host-ID mapping as the pinned branch. The pinned code requires HCCL UB_MEM and
UBC_CTP links; CPU checks do not establish that the selected physical topology
offers those links. Real initialization and correctness must pass before any
performance claim. Results must record their physical host composition.

The original campaign deadline remains `2026-12-14T18:10:37.315996+00:00`.
