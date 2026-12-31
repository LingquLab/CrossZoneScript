# Temporary probe patch on extracted gsw_ideal (M256xN256):
# Compares target 1D-W0-D3PG vs TailD2 vs TailD2+TailSimtPush vs TailD2+Grace2.5 vs TailD2+TailSimtPush+Grace2.5 (W=24, F=1 Cold L2).
import sys

mode = sys.argv[1]  # "bench" or "trace"

# 1. Patch gsw_ideal_types.hpp
t = open("gsw_ideal_types.hpp", encoding="utf-8").read()
t = t.replace(
    "inline constexpr uint32_t kFlagPeerGuardD3   = 1u << 17;",
    "inline constexpr uint32_t kFlagPeerGuardD3   = 1u << 17;\n"
    "inline constexpr uint32_t kFlagTailD2        = 1u << 18;\n"
    "inline constexpr uint32_t kFlagTailSimtPush  = 1u << 19;\n"
    "inline constexpr uint32_t kFlagGrace25       = 1u << 20;",
    1,
)
open("gsw_ideal_types.hpp", "w", encoding="utf-8").write(t)

# 2. Patch gsw_ideal.asc
a = open("gsw_ideal.asc", encoding="utf-8").read()

# 2a. AIC grace spin cycles: 2500ull if kFlagGrace25 else 800ull
old_gr = """                if (grace_flush) {
                    const uint64_t t_miss = DeviceMemOps::now_cycle();
                    while (static_cast<uint32_t>(w >> 32u) != seq &&
                           (DeviceMemOps::now_cycle() - t_miss) < 800ull) {"""
new_gr = """                if (grace_flush) {
                    const uint64_t grace_lim = ((args.flags & kFlagGrace25) != 0u) ? 2500ull : 800ull;
                    const uint64_t t_miss = DeviceMemOps::now_cycle();
                    while (static_cast<uint32_t>(w >> 32u) != seq &&
                           (DeviceMemOps::now_cycle() - t_miss) < grace_lim) {"""
assert old_gr in a
a = a.replace(old_gr, new_gr, 1)

# 2b. Single dispatcher TailD2 + TailSimtPush (popcount >= 4 -> SIMT scatter, < 4 -> scalar)
old_mi = "    const uint32_t max_inflight = depth3_mode ? 3u : kSpscMaxInflight;"
new_mi = (
    "    const bool tail_d2 = ((args.flags & kFlagTailD2) != 0u);\n"
    "    const bool tail_simt_push = ((args.flags & kFlagTailSimtPush) != 0u);\n"
    "    const uint32_t max_inflight = depth3_mode ? 3u : kSpscMaxInflight;"
)
assert old_mi in a
a = a.replace(old_mi, new_mi, 1)

old_loop = "        for (uint32_t target_depth = 1u; target_depth <= max_inflight; ++target_depth) {"
new_loop = (
    "        const uint32_t rem_tiles_now =\n"
    "            (total_dom_tiles[0] - dom_tiles_issued[0]) + (total_dom_tiles[1] - dom_tiles_issued[1]);\n"
    "        const bool in_tail = (rem_tiles_now > 0u) && (cur_g1_b[0] >= NB) && (cur_g1_b[1] >= NB);\n"
    "        const uint32_t cur_max_inf = (tail_d2 && in_tail && max_inflight > 2u) ? 2u : max_inflight;\n"
    "        const bool use_sp_pass = simt_push || (tail_simt_push && in_tail);\n"
    "        for (uint32_t target_depth = 1u; target_depth <= cur_max_inf; ++target_depth) {"
)
assert a.count(old_loop) == 2
idx1 = a.index(old_loop)
idx2 = a.index(old_loop, idx1 + 1)
a = a[:idx2] + new_loop + a[idx2 + len(old_loop):]

old_push_if = """                        if (simt_push) {
                            ub_plo[c] = pk;
                            ub_phi[c] = seq;
                            ub_pidx[c] = seq & kSpscMask;
                            pass_mask |= (1u << c);
                            last_c = c; last_pk = pk; last_seq = seq;"""
new_push_if = """                        if (use_sp_pass) {
                            ub_plo[c] = pk;
                            ub_phi[c] = seq;
                            ub_pidx[c] = seq & kSpscMask;
                            pass_mask |= (1u << c);
                            last_c = c; last_pk = pk; last_seq = seq;"""
assert old_push_if in a
a = a.replace(old_push_if, new_push_if, 1)

old_flush_sp = """            if (simt_push && pass_mask != 0u) {
                if ((pass_mask & (pass_mask - 1u)) == 0u) {
                    const uint64_t w64 = static_cast<uint64_t>(last_pk) | (static_cast<uint64_t>(last_seq) << 32u);
                    DeviceMemOps::store64(&ctrl->ring64[last_c][last_seq & kSpscMask], w64);
                } else {
#ifdef __CCE__
                    if ASCEND_IS_AIV {
                        asc_sync_data_barrier(DSB_UB);
                        asc_sync_notify(PIPE_S, PIPE_V, EVENT_ID6);
                        asc_sync_wait(PIPE_S, PIPE_V, EVENT_ID6);
                        asc_vf_call<vf_gsw_scatter_push64>(
                            cce::dim3(32u), &ctrl->ring64[0][0], pass_mask, ub_plo, ub_phi, ub_pidx);
                        asc_sync_notify(PIPE_V, PIPE_S, EVENT_ID6);
                        asc_sync_wait(PIPE_V, PIPE_S, EVENT_ID6);
                    }
#endif
                }
            }"""
new_flush_sp = """            if (use_sp_pass && pass_mask != 0u) {
                const uint32_t cnt_p = static_cast<uint32_t>(__builtin_popcount(pass_mask));
                if (cnt_p == 1u) {
                    const uint64_t w64 = static_cast<uint64_t>(last_pk) | (static_cast<uint64_t>(last_seq) << 32u);
                    DeviceMemOps::store64(&ctrl->ring64[last_c][last_seq & kSpscMask], w64);
                } else if (tail_simt_push && !simt_push && cnt_p < 4u) {
                    uint32_t m = pass_mask;
                    while (m != 0u) {
                        const uint32_t cc = static_cast<uint32_t>(__builtin_ctz(m));
                        m &= (m - 1u);
                        const uint64_t w64 = static_cast<uint64_t>(ub_plo[cc]) | (static_cast<uint64_t>(ub_phi[cc]) << 32u);
                        DeviceMemOps::store64(&ctrl->ring64[cc][ub_pidx[cc]], w64);
                    }
                } else {
#ifdef __CCE__
                    if ASCEND_IS_AIV {
                        asc_sync_data_barrier(DSB_UB);
                        asc_sync_notify(PIPE_S, PIPE_V, EVENT_ID6);
                        asc_sync_wait(PIPE_S, PIPE_V, EVENT_ID6);
                        asc_vf_call<vf_gsw_scatter_push64>(
                            cce::dim3(32u), &ctrl->ring64[0][0], pass_mask, ub_plo, ub_phi, ub_pidx);
                        asc_sync_notify(PIPE_V, PIPE_S, EVENT_ID6);
                        asc_sync_wait(PIPE_V, PIPE_S, EVENT_ID6);
                    }
#endif
                }
            }"""
assert old_flush_sp in a
a = a.replace(old_flush_sp, new_flush_sp, 1)

open("gsw_ideal.asc", "w", encoding="utf-8").write(a)

# 3. Patch gsw_ideal_host.cpp
h = open("gsw_ideal_host.cpp", encoding="utf-8").read()

if mode == "bench":
    old_gm = '    const char* mode_names[5] = {"2D-Strict", "1D-R64-Str", "1D-Stl-Str", "2D-RW-Str", "1D-W0-D3PG"};'
    new_gm = '    const char* mode_names[1] = {"1D-TD2-SPG"};'
    assert old_gm in h
    h = h.replace(old_gm, new_gm, 1)
    old_gf = """    const uint32_t mode_flags[5] = {
        kFlagTailSharedG2 | kFlagStrictTailShG2,
        kFlagSingleDisp | kFlagSimtPoll | kFlagRing64 | kFlagTailSharedG2 | kFlagStrictTailShG2,
        kFlagSingleDisp | kFlagSimtPoll | kFlagRing64 | kFlagSharedSteal | kFlagTailSharedG2 | kFlagStrictTailShG2,
        kFlagSimtPoll | kFlagSimtPush | kFlagTailSharedG2 | kFlagStrictTailShG2,
        kFlagSingleDisp | kFlagSimtPoll | kFlagRing64 | kFlagSharedSteal | kFlagTailSharedG2 | kFlagStrictTailShG2 | kFlagWave0Self | kFlagDepth3 | kFlagFusedPoll | kFlagPeerGuardD3
    };
    for (uint32_t mode = 0u; mode < 5u; ++mode) {"""
    new_gf = """    const uint32_t k1d_pg = kFlagSingleDisp | kFlagSimtPoll | kFlagRing64 | kFlagSharedSteal | kFlagTailSharedG2 | kFlagStrictTailShG2 | kFlagWave0Self | kFlagDepth3 | kFlagFusedPoll | kFlagPeerGuardD3;
    const uint32_t mode_flags[1] = {
        k1d_pg | kFlagTailD2 | kFlagTailSimtPush | kFlagGrace25
    };
    for (uint32_t mode = 0u; mode < 1u; ++mode) {"""
    assert old_gf in h
    h = h.replace(old_gf, new_gf, 1)

    old_cold = "    for (bool cold_l2 : {true, false}) {"
    new_cold = """    const uint32_t kPGFull = k1DBest | kW0 | kD3 | kFP | kPG;
    cases = {
        {"1D-W0-D3PG               W=24", 3u, a_str, kPGFull,                                              24.0, 0.0, 0u},
        {"1D-TD2 (Scalar, G0.8)    W=24", 3u, a_str, kPGFull | kFlagTailD2,                                24.0, 0.0, 0u},
        {"1D-TD2 + TailSimt(>=4)   W=24", 3u, a_str, kPGFull | kFlagTailD2 | kFlagTailSimtPush,            24.0, 0.0, 0u},
        {"1D-TD2 + FullSimtPush    W=24", 3u, a_str, kPGFull | kFlagTailD2 | kFlagSimtPush,                24.0, 0.0, 0u},
        {"1D-TD2 + Grace2.5        W=24", 3u, a_str, kPGFull | kFlagTailD2 | kFlagGrace25,                 24.0, 0.0, 0u},
        {"1D-TD2 + TailSimt + G2.5 W=24", 3u, a_str, kPGFull | kFlagTailD2 | kFlagTailSimtPush | kFlagGrace25, 24.0, 0.0, 0u},
    };
    for (bool cold_l2 : {true}) {"""
    assert old_cold in h
    h = h.replace(old_cold, new_cold, 1)
    h = h.replace("run_shape_ablation(fn, stream, /*F=*/0u);", "/* skip F=0 */", 1)
    open("gsw_ideal_host.cpp", "w", encoding="utf-8").write(h)
    print("Patched TD2+SimtPush bench OK")
else:
    h = h.replace(
        '{"1D-W0-D3PG M256xN256 W=24", 3u, a_str, k1DBest | kW0 | kD3 | kFP | kPG, 24.0, 0.0, 0u}',
        '{"1D-TD2+TailSimt+G2.5 W=24", 3u, a_str, k1DBest | kW0 | kD3 | kFP | kPG | kFlagTailD2 | kFlagTailSimtPush | kFlagGrace25, 24.0, 0.0, 0u}',
        1,
    )
    open("gsw_ideal_host.cpp", "w", encoding="utf-8").write(h)
    print("Patched TD2+SimtPush trace OK")
