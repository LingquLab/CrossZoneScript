# Temporary probe patch on extracted gsw_ideal (M256xN256):
# Compares target 1D-W0-D3PG vs dynamic tail depth-drop (TailD2, TailD2+R160, TailD21) at W=24 & W=14 (F=1 Cold L2).
import sys

mode = sys.argv[1]  # "bench" or "trace"

# 1. Patch gsw_ideal_types.hpp
t = open("gsw_ideal_types.hpp", encoding="utf-8").read()
t = t.replace(
    "inline constexpr uint32_t kFlagPeerGuardD3   = 1u << 17;",
    "inline constexpr uint32_t kFlagPeerGuardD3   = 1u << 17;\n"
    "inline constexpr uint32_t kFlagTailD2        = 1u << 18;\n"
    "inline constexpr uint32_t kFlagTailD2R160    = 1u << 19;\n"
    "inline constexpr uint32_t kFlagTailD1Last32  = 1u << 20;",
    1,
)
open("gsw_ideal_types.hpp", "w", encoding="utf-8").write(t)

# 2. Patch gsw_ideal.asc
a = open("gsw_ideal.asc", encoding="utf-8").read()
old_mi = "    const uint32_t max_inflight = depth3_mode ? 3u : kSpscMaxInflight;"
new_mi = (
    "    const bool tail_d2 = ((args.flags & kFlagTailD2) != 0u);\n"
    "    const bool tail_d2_r160 = ((args.flags & kFlagTailD2R160) != 0u);\n"
    "    const bool tail_d1_last32 = ((args.flags & kFlagTailD1Last32) != 0u);\n"
    "    const uint32_t max_inflight = depth3_mode ? 3u : kSpscMaxInflight;"
)
assert old_mi in a
a = a.replace(old_mi, new_mi, 1)

old_loop = "        for (uint32_t target_depth = 1u; target_depth <= max_inflight; ++target_depth) {"
new_loop = (
    "        const uint32_t rem_tiles_now =\n"
    "            (total_dom_tiles[0] - dom_tiles_issued[0]) + (total_dom_tiles[1] - dom_tiles_issued[1]);\n"
    "        uint32_t cur_max_inf = max_inflight;\n"
    "        if (rem_tiles_now > 0u) {\n"
    "            const bool in_tail = (tail_d2 && cur_g1_b[0] >= NB && cur_g1_b[1] >= NB) ||\n"
    "                                 (tail_d2_r160 && rem_tiles_now <= 160u);\n"
    "            if (in_tail && cur_max_inf > 2u) cur_max_inf = 2u;\n"
    "            if (tail_d1_last32 && rem_tiles_now <= 32u) cur_max_inf = 1u;\n"
    "        }\n"
    "        for (uint32_t target_depth = 1u; target_depth <= cur_max_inf; ++target_depth) {"
)
assert a.count(old_loop) == 2  # dom_dispatcher + single_dispatcher
# Replace ONLY the second occurrence (single_dispatcher)
idx1 = a.index(old_loop)
idx2 = a.index(old_loop, idx1 + 1)
a = a[:idx2] + new_loop + a[idx2 + len(old_loop):]
open("gsw_ideal.asc", "w", encoding="utf-8").write(a)

# 3. Patch gsw_ideal_host.cpp
h = open("gsw_ideal_host.cpp", encoding="utf-8").read()

if mode == "bench":
    old_gm = '    const char* mode_names[5] = {"2D-Strict", "1D-R64-Str", "1D-Stl-Str", "2D-RW-Str", "1D-W0-D3PG"};'
    new_gm = '    const char* mode_names[2] = {"1D-D3-TD2", "1D-D3-TD21"};'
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
    const uint32_t mode_flags[2] = {
        k1d_pg | kFlagTailD2,
        k1d_pg | kFlagTailD2 | kFlagTailD1Last32
    };
    for (uint32_t mode = 0u; mode < 2u; ++mode) {"""
    assert old_gf in h
    h = h.replace(old_gf, new_gf, 1)

    old_cold = "    for (bool cold_l2 : {true, false}) {"
    new_cold = """    const uint32_t kPGFull = k1DBest | kW0 | kD3 | kFP | kPG;
    cases = {
        {"1D-W0-D3PG       W=24", 3u, a_str, kPGFull,                                    24.0, 0.0, 0u},
        {"1D-W0-D3+TailD2  W=24", 3u, a_str, kPGFull | kFlagTailD2,                      24.0, 0.0, 0u},
        {"1D-W0-D3+R160D2  W=24", 3u, a_str, kPGFull | kFlagTailD2R160,                  24.0, 0.0, 0u},
        {"1D-W0-D3+TD2+D1  W=24", 3u, a_str, kPGFull | kFlagTailD2 | kFlagTailD1Last32,  24.0, 0.0, 0u},
        {"1D-W0-D3PG       W=14", 3u, a_str, kPGFull,                                    14.0, 0.0, 0u},
        {"1D-W0-D3+TailD2  W=14", 3u, a_str, kPGFull | kFlagTailD2,                      14.0, 0.0, 0u},
    };
    for (bool cold_l2 : {true}) {"""
    assert old_cold in h
    h = h.replace(old_cold, new_cold, 1)
    h = h.replace("run_shape_ablation(fn, stream, /*F=*/0u);", "/* skip F=0 */", 1)
    open("gsw_ideal_host.cpp", "w", encoding="utf-8").write(h)
    print("Patched TailD2 bench OK")
else:
    h = h.replace(
        '{"1D-W0-D3PG M256xN256 W=24", 3u, a_str, k1DBest | kW0 | kD3 | kFP | kPG, 24.0, 0.0, 0u}',
        '{"1D-W0-D3+TailD2 M256xN256 W=24", 3u, a_str, k1DBest | kW0 | kD3 | kFP | kPG | kFlagTailD2, 24.0, 0.0, 0u}',
        1,
    )
    open("gsw_ideal_host.cpp", "w", encoding="utf-8").write(h)
    print("Patched TailD2 trace OK")
