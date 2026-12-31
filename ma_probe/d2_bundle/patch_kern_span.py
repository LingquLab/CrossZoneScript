# Patches extracted gsw_ideal to measure exact device-side kernel span:
#   Kern = max(core_exit[0..63]) - min(core_entry[0..63])
# across all 64 active cores (32 AIC + 16 W + 15 S + Disp 0) for target 1D M256xN256 Cold L2 (30 iters).

# 1. gsw_ideal_types.hpp
t = open("gsw_ideal_types.hpp", encoding="utf-8").read()
old_telem_end = """    uint32_t completed_blocks[2];
};"""
new_telem_end = """    uint32_t completed_blocks[2];
    alignas(128) uint64_t core_entry[64];
    alignas(128) uint64_t core_exit[64];
};"""
assert old_telem_end in t
t = t.replace(old_telem_end, new_telem_end, 1)
open("gsw_ideal_types.hpp", "w", encoding="utf-8").write(t)

# 2. gsw_ideal.asc: capture t_k0 right after asc_init() and record core_entry/core_exit right before return
a = open("gsw_ideal.asc", encoding="utf-8").read()
old_entry = """extern "C" __global__ __mix__(1, 2) void gsw_ideal_run(GswArgs args) {
    asc_init();
    if ASCEND_IS_AIC {
        const uint32_t aic = static_cast<uint32_t>(asc_get_block_idx());
        if (aic < kMaxAICores) {
            run_gsw_aic(args, aic);
        }
    } else if ASCEND_IS_AIV {
        const uint32_t bidx = static_cast<uint32_t>(asc_get_block_idx());
        const uint32_t sub = static_cast<uint32_t>(asc_get_sub_block_id());
        if (bidx >= kMaxAICores || sub >= 2u) return;

        // Per-Die Dispatchers: Core 0 AIV1 (Dom 0) and Core 16 AIV0 (Dom 1)
        // Or Single Global Dispatcher (kFlagSingleDisp): Core 0 AIV1 only, Core 16 AIV0 idle
        if (bidx == 0u && sub == 1u) {
            if ((args.flags & kFlagSingleDisp) != 0u) {
                run_gsw_single_dispatcher(args);
            } else {
                run_gsw_dom_dispatcher(args, 0u);
            }
            return;
        }
        if (bidx == 16u && sub == 0u) {
            if ((args.flags & kFlagSingleDisp) == 0u) {
                run_gsw_dom_dispatcher(args, 1u);
            }
            return;
        }

        // All other AIV0 stay idle; AIV1 on odd cores -> Pool W, even cores 2..30 -> Pool S
        if (sub != 1u) return;
        if ((bidx & 1u) != 0u) {
            run_gsw_weights(args, bidx >> 1u);
        } else if (bidx >= 2u) {
            const uint32_t s_lid = (bidx >> 1u) - 1u;
            const uint32_t dom = (bidx < 16u) ? 0u : 1u;
            run_gsw_swiglu(args, s_lid, dom);
        }
    }
}"""
new_entry = """extern "C" __global__ __mix__(1, 2) void gsw_ideal_run(GswArgs args) {
    asc_init();
    const uint64_t t_k0 = DeviceMemOps::now_cycle();
    auto* telem = reinterpret_cast<__gm__ GswTelem*>(static_cast<uintptr_t>(args.telem_ptr));
    if ASCEND_IS_AIC {
        const uint32_t aic = static_cast<uint32_t>(asc_get_block_idx());
        if (aic < kMaxAICores) {
            run_gsw_aic(args, aic);
            if (telem != nullptr) {
                DeviceMemOps::store64(&telem->core_entry[aic], t_k0);
                DeviceMemOps::store64(&telem->core_exit[aic], DeviceMemOps::now_cycle());
            }
        }
    } else if ASCEND_IS_AIV {
        const uint32_t bidx = static_cast<uint32_t>(asc_get_block_idx());
        const uint32_t sub = static_cast<uint32_t>(asc_get_sub_block_id());
        if (bidx >= kMaxAICores || sub >= 2u) return;

        if (bidx == 0u && sub == 1u) {
            if ((args.flags & kFlagSingleDisp) != 0u) {
                run_gsw_single_dispatcher(args);
            } else {
                run_gsw_dom_dispatcher(args, 0u);
            }
            if (telem != nullptr) {
                DeviceMemOps::store64(&telem->core_entry[63u], t_k0);
                DeviceMemOps::store64(&telem->core_exit[63u], DeviceMemOps::now_cycle());
            }
            return;
        }
        if (bidx == 16u && sub == 0u) {
            if ((args.flags & kFlagSingleDisp) == 0u) {
                run_gsw_dom_dispatcher(args, 1u);
            }
            return;
        }

        if (sub != 1u) return;
        if ((bidx & 1u) != 0u) {
            const uint32_t w_lid = bidx >> 1u;
            run_gsw_weights(args, w_lid);
            if (telem != nullptr) {
                DeviceMemOps::store64(&telem->core_entry[32u + w_lid], t_k0);
                DeviceMemOps::store64(&telem->core_exit[32u + w_lid], DeviceMemOps::now_cycle());
            }
        } else if (bidx >= 2u) {
            const uint32_t s_lid = (bidx >> 1u) - 1u;
            const uint32_t dom = (bidx < 16u) ? 0u : 1u;
            run_gsw_swiglu(args, s_lid, dom);
            if (telem != nullptr) {
                DeviceMemOps::store64(&telem->core_entry[48u + s_lid], t_k0);
                DeviceMemOps::store64(&telem->core_exit[48u + s_lid], DeviceMemOps::now_cycle());
            }
        }
    }
}"""
assert old_entry in a
a = a.replace(old_entry, new_entry, 1)
open("gsw_ideal.asc", "w", encoding="utf-8").write(a)

# 3. gsw_ideal_host.cpp: target 1D rows only (Cold L2, 30 iters) + exact KernSpan breakdown
h = open("gsw_ideal_host.cpp", encoding="utf-8").read()
h = h.replace("run_golden_wraparound_test(fn, stream);", "/* skip golden */", 1)
h = h.replace("run_shape_ablation(fn, stream, /*F=*/0u);", "/* skip F=0 */", 1)

old_cold = "    for (bool cold_l2 : {true, false}) {"
new_cold = """    const uint32_t kPGFull = k1DBest | kW0 | kD3 | kFP | kPG;
    cases = {
        {"1D-W0-D3TD2 W=24", 3u, a_str, kPGFull | kTD2, 24.0, 0.0, 0u},
        {"1D-W0-D3TD2 W=14", 3u, a_str, kPGFull | kTD2, 14.0, 0.0, 0u},
        {"1D-W0-D3PG  W=24", 3u, a_str, kPGFull,        24.0, 0.0, 0u},
    };
    for (bool cold_l2 : {true}) {"""
assert old_cold in h
h = h.replace(old_cold, new_cold, 1)

old_hdr = '        std::printf("  %-30s | ACLp50 | ACLAvg | 2ptp50 | 2ptAvg | 32均  | TFLOP | 峰值%%  |  WEnd |  SEnd | Wait(W1/W2/A)\\n", "方案");'
new_hdr = '        std::printf("  %-18s | ACLp50 | ACLAvg | KernP50| KernAvg| 2ptP50 | 2ptAvg | En->G | G->Ex | ACL-K | Disp-G\\n", "方案");'
assert old_hdr in h
h = h.replace(old_hdr, new_hdr, 1)

old_vecs = "            std::vector<double> v_acl, v_2pt, v_m32, v_w0, v_we, v_se;"
new_vecs = "            std::vector<double> v_acl, v_2pt, v_m32, v_w0, v_we, v_se, v_kern, v_eng, v_gex, v_aclk, v_dg;"
assert old_vecs in h
h = h.replace(old_vecs, new_vecs, 1)

old_push = "                    v_2pt.push_back(static_cast<double>(tmax - tmin) / 1000.0);"
new_push = """                    v_2pt.push_back(static_cast<double>(tmax - tmin) / 1000.0);
                    uint64_t kmin = ~0ull, kmax = 0ull;
                    for (uint32_t i = 0u; i < 64u; ++i) {
                        if (h_telem.core_entry[i] > 0ull) kmin = std::min(kmin, h_telem.core_entry[i]);
                        if (h_telem.core_exit[i] > 0ull) kmax = std::max(kmax, h_telem.core_exit[i]);
                    }
                    const double k_us = static_cast<double>(kmax - kmin) / 1000.0;
                    v_kern.push_back(k_us);
                    v_eng.push_back((tmin > kmin) ? static_cast<double>(tmin - kmin) / 1000.0 : 0.0);
                    v_gex.push_back((kmax > tmax) ? static_cast<double>(kmax - tmax) / 1000.0 : 0.0);
                    v_aclk.push_back(static_cast<double>(ms) * 1000.0 - k_us);
                    v_dg.push_back((h_telem.core_exit[63] > tmax) ? static_cast<double>(h_telem.core_exit[63] - tmax) / 1000.0 : 0.0);"""
assert old_push in h
h = h.replace(old_push, new_push, 1)

old_print = """            std::printf("  %-30s | %6.2f | %6.2f | %6.2f | %6.2f | %5.1f | %5.1f | %5.1f%% | %5.1f | %5.1f | %4.1f/%4.1f/%4.1f\\n",
                        cs.name, acl_p50, acl_mean, t2p_p50, t2p_mean, m32_p50, tflops, util,
                        median_of(v_we), median_of(v_se),
                        median_of(v_ww1), median_of(v_ww2), median_of(v_wa));"""
new_print = """            auto avg_of = [](const std::vector<double>& v) {
                double s = 0.0; for (double x : v) s += x; return s / static_cast<double>(v.size());
            };
            std::printf("  %-18s | %6.2f | %6.2f | %6.2f | %6.2f | %6.2f | %6.2f | %5.2f | %5.2f | %5.2f | %6.2f\\n",
                        cs.name, acl_p50, acl_mean, median_of(v_kern), avg_of(v_kern),
                        t2p_p50, t2p_mean, avg_of(v_eng), avg_of(v_gex), avg_of(v_aclk), avg_of(v_dg));"""
assert old_print in h
h = h.replace(old_print, new_print, 1)

open("gsw_ideal_host.cpp", "w", encoding="utf-8").write(h)
print("Patched KernSpan OK")
