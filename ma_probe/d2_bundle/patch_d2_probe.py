# Temporary probe patch on extracted gsw_ideal (M256xN256):
# Compares target single-dispatcher Depth=3 vs Depth=2 vs Depth=2+PG1 (W=14, W=24, F=1 Cold L2 only).
import sys

mode = sys.argv[1]  # "bench" or "trace"

# 1. Patch gsw_ideal_types.hpp
t = open("gsw_ideal_types.hpp", encoding="utf-8").read()
t = t.replace(
    "inline constexpr uint32_t kFlagPeerGuardD3   = 1u << 17;",
    "inline constexpr uint32_t kFlagPeerGuardD3   = 1u << 17;\n"
    "inline constexpr uint32_t kFlagDepth2        = 1u << 18;\n"
    "inline constexpr uint32_t kFlagPeerGuardD2   = 1u << 19;",
    1,
)
open("gsw_ideal_types.hpp", "w", encoding="utf-8").write(t)

# 2. Patch gsw_ideal.asc
a = open("gsw_ideal.asc", encoding="utf-8").read()
old_mi = "    const uint32_t max_inflight = depth3_mode ? 3u : kSpscMaxInflight;"
new_mi = (
    "    const bool depth2_mode = ((args.flags & kFlagDepth2) != 0u);\n"
    "    const bool peer_guard_d2 = ((args.flags & kFlagPeerGuardD2) != 0u);\n"
    "    const uint32_t max_inflight = depth2_mode ? 2u : (depth3_mode ? 3u : kSpscMaxInflight);"
)
assert old_mi in a
a = a.replace(old_mi, new_mi, 1)

old_pg = "            if (peer_guard_d3 && target_depth >= 2u && ((!done0 && empty[0]) || (!done1 && empty[1]))) break;"
new_pg = (
    old_pg + "\n"
    "            if (peer_guard_d2 && target_depth >= 1u && ((!done0 && empty[0]) || (!done1 && empty[1]))) break;"
)
assert old_pg in a
a = a.replace(old_pg, new_pg, 1)
open("gsw_ideal.asc", "w", encoding="utf-8").write(a)

# 3. Patch gsw_ideal_host.cpp
h = open("gsw_ideal_host.cpp", encoding="utf-8").read()

if mode == "bench":
    # Golden: test ONLY 1D-W0-D2 and 1D-W0-D2PG1
    old_gm = '    const char* mode_names[5] = {"2D-Strict", "1D-R64-Str", "1D-Stl-Str", "2D-RW-Str", "1D-W0-D3PG"};'
    new_gm = '    const char* mode_names[2] = {"1D-W0-D2", "1D-W0-D2PG1"};'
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
    new_gf = """    const uint32_t k1d_base = kFlagSingleDisp | kFlagSimtPoll | kFlagRing64 | kFlagSharedSteal | kFlagTailSharedG2 | kFlagStrictTailShG2 | kFlagWave0Self | kFlagFusedPoll;
    const uint32_t mode_flags[2] = {
        k1d_base | kFlagDepth2,
        k1d_base | kFlagDepth2 | kFlagPeerGuardD2
    };
    for (uint32_t mode = 0u; mode < 2u; ++mode) {"""
    assert old_gf in h
    h = h.replace(old_gf, new_gf, 1)

    old_cold = "    for (bool cold_l2 : {true, false}) {"
    new_cold = """    cases = {
        {"1D-W0-D3PG  W=14", 3u, a_str, k1DBest | kW0 | kD3 | kFP | kPG,               14.0, 0.0, 0u},
        {"1D-W0-D3PG  W=24", 3u, a_str, k1DBest | kW0 | kD3 | kFP | kPG,               24.0, 0.0, 0u},
        {"1D-W0-D2    W=14", 3u, a_str, k1DBest | kW0 | kFP | kFlagDepth2,             14.0, 0.0, 0u},
        {"1D-W0-D2    W=24", 3u, a_str, k1DBest | kW0 | kFP | kFlagDepth2,             24.0, 0.0, 0u},
        {"1D-W0-D2PG1 W=14", 3u, a_str, k1DBest | kW0 | kFP | kFlagDepth2 | kFlagPeerGuardD2, 14.0, 0.0, 0u},
        {"1D-W0-D2PG1 W=24", 3u, a_str, k1DBest | kW0 | kFP | kFlagDepth2 | kFlagPeerGuardD2, 24.0, 0.0, 0u},
    };
    for (bool cold_l2 : {true}) {"""
    assert old_cold in h
    h = h.replace(old_cold, new_cold, 1)
    h = h.replace("run_shape_ablation(fn, stream, /*F=*/0u);", "/* skip F=0 */", 1)
    open("gsw_ideal_host.cpp", "w", encoding="utf-8").write(h)
    print("Patched D2 bench OK")
else:
    # trace mode: run make_trace_m256.py first, then switch case to 1D-W0-D2 W=24
    h = h.replace(
        '{"1D-W0-D3PG M256xN256 W=24", 3u, a_str, k1DBest | kW0 | kD3 | kFP | kPG, 24.0, 0.0, 0u}',
        '{"1D-W0-D2 M256xN256 W=24", 3u, a_str, k1DBest | kW0 | kFP | kFlagDepth2, 24.0, 0.0, 0u}',
        1,
    )
    open("gsw_ideal_host.cpp", "w", encoding="utf-8").write(h)
    print("Patched D2 trace OK")
