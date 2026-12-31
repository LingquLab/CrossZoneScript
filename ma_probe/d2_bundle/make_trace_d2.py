# Patches examples/gsw_ideal (Wave-0 + Adaptive SIMT Push) to capture a Perfetto trace JSON
# for the optimal 1D single-dispatcher configuration (F=1, Cold L2).

# 1. Patch gsw_ideal_types.hpp
t = open("gsw_ideal_types.hpp", encoding="utf-8").read()
old_telem = """struct alignas(128) GswTelem {
    uint64_t aic_begin[kMaxAICores];"""
new_telem = """struct GswTraceEvent {
    uint64_t t0;
    uint64_t t1;
    uint16_t kind;  // 1=AIC_WaitInit, 2=ShGMM1, 3=RtGMM1, 4=RtGMM2, 5=ShGMM2, 6=W1, 7=W2, 8=SwiGLU, 9=DispInit, 10=DispRun
    uint16_t a0;
    uint16_t a1;
    uint16_t a2;
};
inline constexpr uint32_t kTraceLanes = 65u;
inline constexpr uint32_t kTraceCap = 96u;

struct alignas(128) GswTelem {
    uint64_t aic_begin[kMaxAICores];"""
assert old_telem in t
t = t.replace(old_telem, new_telem, 1)

old_telem_end = """    uint32_t completed_blocks[2];
};"""
new_telem_end = """    uint32_t completed_blocks[2];
    alignas(128) uint32_t trace_cnt[kTraceLanes];
    alignas(128) GswTraceEvent trace_ev[kTraceLanes][kTraceCap];
};"""
assert old_telem_end in t
t = t.replace(old_telem_end, new_telem_end, 1)
open("gsw_ideal_types.hpp", "w", encoding="utf-8").write(t)

# 2. Patch gsw_ideal.asc
a = open("gsw_ideal.asc", encoding="utf-8").read()

helper = """
__aicore__ inline void gsw_trace_push(
    __gm__ GswTelem* telem, uint32_t lane, uint32_t& cnt,
    uint64_t t0, uint64_t t1, uint16_t kind, uint16_t a0, uint16_t a1, uint16_t a2
) {
    if (telem == nullptr || cnt >= kTraceCap) return;
    __gm__ GswTraceEvent* ev = &telem->trace_ev[lane][cnt++];
    ev->t0 = t0;
    ev->t1 = t1;
    ev->kind = kind;
    ev->a0 = a0;
    ev->a1 = a1;
    ev->a2 = a2;
}
"""
assert "namespace {\n" in a
a = a.replace("namespace {\n", "namespace {\n" + helper, 1)

# 2a. Pool G (AIC 0..31): Wave-0 + loop
old_aic_init = "    const uint64_t t_entry = DeviceMemOps::now_cycle();"
new_aic_init = "    const uint64_t t_entry = DeviceMemOps::now_cycle();\n    uint32_t tr_cnt = 0u;"
assert old_aic_init in a
a = a.replace(old_aic_init, new_aic_init, 1)

old_w0 = """                t_start = DeviceMemOps::now_cycle();
                exec.execute(args, w0_pk, my_valid, my_first, ctrl, &ctrl->retire_seq[lid].val, 1u);
                next_seq = 2u;"""
new_w0 = """                t_start = DeviceMemOps::now_cycle();
                gsw_trace_push(telem, lid, tr_cnt, t_entry, t_start, 1u, static_cast<uint16_t>(lid), 0u, 0u);
                exec.execute(args, w0_pk, my_valid, my_first, ctrl, &ctrl->retire_seq[lid].val, 1u);
                gsw_trace_push(telem, lid, tr_cnt, t_start, DeviceMemOps::now_cycle(), 2u,
                               static_cast<uint16_t>(b), static_cast<uint16_t>(my_a), 0u);
                next_seq = 2u;"""
assert old_w0 in a
a = a.replace(old_w0, new_w0, 1)

old_aic_done = """            if (telem != nullptr) {
                DeviceMemOps::store64(&telem->aic_begin[lid], tiles_done > 0u ? t_start : t_end);
                DeviceMemOps::store64(&telem->aic_end[lid], t_end);
                DeviceMemOps::store32(&telem->aic_tiles[lid], tiles_done);
            }"""
new_aic_done = """            if (telem != nullptr) {
                DeviceMemOps::store64(&telem->aic_begin[lid], tiles_done > 0u ? t_start : t_end);
                DeviceMemOps::store64(&telem->aic_end[lid], t_end);
                DeviceMemOps::store32(&telem->aic_tiles[lid], tiles_done);
                DeviceMemOps::barrier_ddr();
                DeviceMemOps::store32(&telem->trace_cnt[lid], tr_cnt);
            }"""
assert old_aic_done in a
a = a.replace(old_aic_done, new_aic_done, 1)

old_aic_exec = """        if (tiles_done == 0u) t_start = DeviceMemOps::now_cycle();
        const uint32_t bid = packed & 0x3fu;
        const uint32_t val_m = wave0_self ? gm_blocks[bid].valid : static_cast<uint32_t>(b_valid[bid]);
        const uint32_t fst_m = wave0_self ? gm_blocks[bid].first : static_cast<uint32_t>(b_first[bid]);
        exec.execute(args, packed, val_m, fst_m, ctrl, &ctrl->retire_seq[lid].val, seq);
        ++tiles_done;"""
new_aic_exec = """        const uint64_t tt0 = DeviceMemOps::now_cycle();
        if (tiles_done == 0u) {
            t_start = tt0;
            gsw_trace_push(telem, lid, tr_cnt, t_entry, tt0, 1u, static_cast<uint16_t>(lid), 0u, 0u);
        }
        const uint32_t bid = packed & 0x3fu;
        const uint32_t t_exp = (packed >> 19u) & 0x7u;
        const uint32_t t_ly  = (packed >> 22u) & 0x3u;
        const uint32_t t_knd = (packed >> 24u) & 0x1u;
        const uint32_t t_nt  = (packed >> 25u) & 0xfu;
        const uint32_t val_m = wave0_self ? gm_blocks[bid].valid : static_cast<uint32_t>(b_valid[bid]);
        const uint32_t fst_m = wave0_self ? gm_blocks[bid].first : static_cast<uint32_t>(b_first[bid]);
        exec.execute(args, packed, val_m, fst_m, ctrl, &ctrl->retire_seq[lid].val, seq);
        const uint64_t tt1 = DeviceMemOps::now_cycle();
        const uint16_t evk = (t_ly == 1u) ? (t_knd ? 2u : 3u) : (t_knd ? 5u : 4u);
        gsw_trace_push(telem, lid, tr_cnt, tt0, tt1, evk,
                       static_cast<uint16_t>(bid), static_cast<uint16_t>(t_nt), static_cast<uint16_t>(t_exp));
        ++tiles_done;"""
assert old_aic_exec in a
a = a.replace(old_aic_exec, new_aic_exec, 1)

# 2b. Pool W (lanes 32..47)
old_w_init = "    const uint64_t t_w0 = DeviceMemOps::now_cycle();"
new_w_init = "    const uint64_t t_w0 = DeviceMemOps::now_cycle();\n    uint32_t tr_cnt = 0u;"
assert old_w_init in a
a = a.replace(old_w_init, new_w_init, 1)

old_w_start = "            const bool fast_w1_e0 = ((args.flags & kFlagFastW1E0) != 0u) && (layer_idx == 0u) && (e == 0u);"
new_w_start = "            const uint64_t tw_exp0 = DeviceMemOps::now_cycle();\n" + old_w_start
assert old_w_start in a
a = a.replace(old_w_start, new_w_start, 1)

old_w_end_exp = """            notify<PIPE_MTE3, PIPE_S>(ev_drained);
            wait<PIPE_MTE3, PIPE_S>(ev_drained);
            asc_sync_data_barrier(DSB_DDR);"""
new_w_end_exp = old_w_end_exp + """
            gsw_trace_push(telem, 32u + w_lid, tr_cnt, tw_exp0, DeviceMemOps::now_cycle(),
                           static_cast<uint16_t>(layer_idx == 0u ? 6u : 7u),
                           static_cast<uint16_t>(e), static_cast<uint16_t>(w_slot), static_cast<uint16_t>(dom));"""
assert old_w_end_exp in a
a = a.replace(old_w_end_exp, new_w_end_exp, 1)

old_w_exit = """    if (telem != nullptr) {
        DeviceMemOps::store64(&telem->w_begin[w_lid], t_w0);
        DeviceMemOps::store64(&telem->w_end[w_lid], DeviceMemOps::now_cycle());
    }"""
new_w_exit = """    if (telem != nullptr) {
        DeviceMemOps::store64(&telem->w_begin[w_lid], t_w0);
        DeviceMemOps::store64(&telem->w_end[w_lid], DeviceMemOps::now_cycle());
        DeviceMemOps::barrier_ddr();
        DeviceMemOps::store32(&telem->trace_cnt[32u + w_lid], tr_cnt);
    }"""
assert old_w_exit in a
a = a.replace(old_w_exit, new_w_exit, 1)

# 2c. Pool S (lanes 48..62)
old_s_init = "    const uint64_t t_s0 = DeviceMemOps::now_cycle();"
new_s_init = "    const uint64_t t_s0 = DeviceMemOps::now_cycle();\n    uint32_t tr_cnt = 0u;"
assert old_s_init in a
a = a.replace(old_s_init, new_s_init, 1)

old_s_run = "            engine.run_slice(args, ctrl, b, act_slot, kind, valid, a);"
new_s_run = """            const uint64_t ts_sl0 = DeviceMemOps::now_cycle();
            engine.run_slice(args, ctrl, b, act_slot, kind, valid, a);
            gsw_trace_push(telem, 48u + s_lid, tr_cnt, ts_sl0, DeviceMemOps::now_cycle(), 8u,
                           static_cast<uint16_t>(b), static_cast<uint16_t>(a), static_cast<uint16_t>(act_slot));"""
assert old_s_run in a
a = a.replace(old_s_run, new_s_run, 1)

old_s_exit = """    if (telem != nullptr) {
        DeviceMemOps::store64(&telem->s_end[s_lid], DeviceMemOps::now_cycle());
    }"""
new_s_exit = """    if (telem != nullptr) {
        DeviceMemOps::store64(&telem->s_end[s_lid], DeviceMemOps::now_cycle());
        DeviceMemOps::barrier_ddr();
        DeviceMemOps::store32(&telem->trace_cnt[48u + s_lid], tr_cnt);
    }"""
assert old_s_exit in a
a = a.replace(old_s_exit, new_s_exit, 1)

# 2d. Single Dispatcher (lane 63)
old_sd_top = "__aicore__ __attribute__((noinline)) void run_gsw_single_dispatcher(const GswArgs& args) {"
new_sd_top = old_sd_top + "\n    const uint64_t t_disp_entry = DeviceMemOps::now_cycle();\n    uint32_t dtr_cnt = 0u;"
assert old_sd_top in a
a = a.replace(old_sd_top, new_sd_top, 1)

old_sd_end = """        DeviceMemOps::store32(&telem->completed_blocks[1], completed_blocks);
    }
    asc_sync_pipe(PIPE_ALL);"""
new_sd_end = """        DeviceMemOps::store32(&telem->completed_blocks[1], completed_blocks);
        const uint64_t t_disp_end = DeviceMemOps::now_cycle();
        gsw_trace_push(telem, 63u, dtr_cnt, t_disp_entry, t_disp0, 9u, 0u, 0u, 0u);
        gsw_trace_push(telem, 63u, dtr_cnt, t_disp0, t_disp_end, 10u, 0u, 0u, 0u);
        DeviceMemOps::barrier_ddr();
        DeviceMemOps::store32(&telem->trace_cnt[63u], dtr_cnt);
    }
    asc_sync_pipe(PIPE_ALL);"""
assert old_sd_end in a
a = a.replace(old_sd_end, new_sd_end, 1)

open("gsw_ideal.asc", "w", encoding="utf-8").write(a)

# 3. Patch gsw_ideal_host.cpp: trace ONLY 1D-Stl+Str + Wave0 + AdaptS
h = open("gsw_ideal_host.cpp", encoding="utf-8").read()

dump_fn = """
static void dump_chrome_trace(const char* out_path, const GswTelem& t, const char* title) {
    uint64_t t0_min = ~0ull;
    for (uint32_t l = 0u; l < kTraceLanes; ++l) {
        const uint32_t n = std::min(t.trace_cnt[l], kTraceCap);
        for (uint32_t i = 0u; i < n; ++i) {
            if (t.trace_ev[l][i].t0 > 0ull) t0_min = std::min(t0_min, t.trace_ev[l][i].t0);
        }
    }
    if (t0_min == ~0ull) return;
    FILE* fp = std::fopen(out_path, "w");
    if (!fp) return;
    std::fprintf(fp, "{\\"displayTimeUnit\\":\\"ns\\",\\"traceEvents\\":[\\n");
    std::fprintf(fp, "{\\"name\\":\\"process_name\\",\\"ph\\":\\"M\\",\\"pid\\":0,\\"args\\":{\\"name\\":\\"0. Dispatcher (%s)\\"}},\\n", title);
    std::fprintf(fp, "{\\"name\\":\\"process_name\\",\\"ph\\":\\"M\\",\\"pid\\":1,\\"args\\":{\\"name\\":\\"1. Pool G (32 AIC)\\"}},\\n");
    std::fprintf(fp, "{\\"name\\":\\"process_name\\",\\"ph\\":\\"M\\",\\"pid\\":2,\\"args\\":{\\"name\\":\\"2. Pool W (16 AIV)\\"}},\\n");
    std::fprintf(fp, "{\\"name\\":\\"process_name\\",\\"ph\\":\\"M\\",\\"pid\\":3,\\"args\\":{\\"name\\":\\"3. Pool S (15 AIV)\\"}},\\n");
    for (uint32_t d = 0u; d < 1u; ++d)
        std::fprintf(fp, "{\\"name\\":\\"thread_name\\",\\"ph\\":\\"M\\",\\"pid\\":0,\\"tid\\":%u,\\"args\\":{\\"name\\":\\"Disp %u\\"}},\\n", d, d);
    for (uint32_t c = 0u; c < 32u; ++c)
        std::fprintf(fp, "{\\"name\\":\\"thread_name\\",\\"ph\\":\\"M\\",\\"pid\\":1,\\"tid\\":%u,\\"args\\":{\\"name\\":\\"AIC %02u (Die %u)\\"}},\\n", c, c, c >> 4);
    for (uint32_t w = 0u; w < 16u; ++w)
        std::fprintf(fp, "{\\"name\\":\\"thread_name\\",\\"ph\\":\\"M\\",\\"pid\\":2,\\"tid\\":%u,\\"args\\":{\\"name\\":\\"W %02u (Die %u)\\"}},\\n", w, w, w >> 3);
    for (uint32_t s = 0u; s < 15u; ++s)
        std::fprintf(fp, "{\\"name\\":\\"thread_name\\",\\"ph\\":\\"M\\",\\"pid\\":3,\\"tid\\":%u,\\"args\\":{\\"name\\":\\"S %02u (Die %u)\\"}},\\n", s, s, s < 7u ? 0u : 1u);

    bool first = true;
    for (uint32_t l = 0u; l < kTraceLanes; ++l) {
        const uint32_t n = std::min(t.trace_cnt[l], kTraceCap);
        uint32_t pid = 0u, tid = 0u;
        if (l < 32u) { pid = 1u; tid = l; }
        else if (l < 48u) { pid = 2u; tid = l - 32u; }
        else if (l < 63u) { pid = 3u; tid = l - 48u; }
        else { pid = 0u; tid = l - 63u; }

        for (uint32_t i = 0u; i < n; ++i) {
            const auto& e = t.trace_ev[l][i];
            if (e.t1 <= e.t0 || e.t0 < t0_min) continue;
            const double ts = static_cast<double>(e.t0 - t0_min) / 1000.0;
            const double dur = static_cast<double>(e.t1 - e.t0) / 1000.0;
            char name[64];
            const char* cname = "good";
            switch (e.kind) {
                case 1u: std::snprintf(name, sizeof(name), "WaitFirstTile"); cname = "terrible"; break;
                case 2u: std::snprintf(name, sizeof(name), "ShGMM1 b%u n%u", e.a0, e.a1); cname = "rail_load"; break;
                case 3u: std::snprintf(name, sizeof(name), "RtGMM1 e%u b%u n%u", e.a2, e.a0, e.a1); cname = "good"; break;
                case 4u: std::snprintf(name, sizeof(name), "RtGMM2 e%u b%u j%u", e.a2, e.a0, e.a1); cname = "thread_state_runnable"; break;
                case 5u: std::snprintf(name, sizeof(name), "ShGMM2 b%u j%u", e.a0, e.a1); cname = "olive"; break;
                case 6u: std::snprintf(name, sizeof(name), "W1[e%u] s%u", e.a0, e.a1); cname = "yellow"; break;
                case 7u: std::snprintf(name, sizeof(name), "W2[e%u] s%u", e.a0, e.a1); cname = "rail_animation"; break;
                case 8u: std::snprintf(name, sizeof(name), "SwiGLU b%u a%u", e.a0, e.a1); cname = "thread_state_iowait"; break;
                case 9u: std::snprintf(name, sizeof(name), "DispInit d%u", e.a0); cname = "bad"; break;
                case 10u: std::snprintf(name, sizeof(name), "DispRun d%u", e.a0); cname = "grey"; break;
                default: std::snprintf(name, sizeof(name), "Ev%u", e.kind); break;
            }
            std::fprintf(fp, "%s{\\"name\\":\\"%s\\",\\"cat\\":\\"gsw\\",\\"ph\\":\\"X\\",\\"ts\\":%.3f,\\"dur\\":%.3f,\\"pid\\":%u,\\"tid\\":%u,\\"cname\\":\\"%s\\"}",
                         first ? "" : ",\\n", name, ts, dur, pid, tid, cname);
            first = false;
        }
    }
    std::fprintf(fp, "\\n]}\\n");
    std::fclose(fp);
}
"""

assert "static void run_shape_ablation" in h
h = h.replace("static void run_shape_ablation", dump_fn + "\nstatic void run_shape_ablation", 1)

old_cases = """        cases = {
            {"1D-Base  (D4, W14, FastE0)",    3u, 24u, k1DBest,                  14.0, 0.0, 0u},
            {"1D-D2    (D2, W14, FastE0)",    3u, 24u, k1DBest | kD2,            14.0, 0.0, 0u},
            {"1D-W0-D2 (D2, W14, FastE0)",    3u, 24u, k1DBest | kW0 | kD2,      14.0, 0.0, 0u},
            {"1D-W0-D2 (D2, W16, PacedE0)",   3u, 24u, k1DNoFastE0 | kW0 | kD2,  16.0, 0.0, 0u},
            {"1D-W0-D2+AS (D2, W14, FastE0)", 3u, 24u, k1DBest | kW0 | kD2 | kAS,14.0, 0.0, 0u},
        };"""
new_cases = """        cases = {
            {"1D-D2-FastE0",        3u, 24u, k1DBest | kD2,           14.0, 0.0, 0u},
            {"1D-W0-D2-FastE0",     3u, 24u, k1DBest | kW0 | kD2,     14.0, 0.0, 0u},
            {"1D-W0-D2-PacedW16",   3u, 24u, k1DNoFastE0 | kW0 | kD2, 16.0, 0.0, 0u},
        };"""
assert old_cases in h
h = h.replace(old_cases, new_cases, 1)
h = h.replace("constexpr int kIters = 30;", "constexpr int kIters = 10;", 1)
h = h.replace("run_golden_wraparound_test(fn, stream);", "/* skipped in trace pass */", 1)

old_after = """            std::printf("  %-30s | %6.2f | %6.2f | %6.2f | %5.1f | %5.1f | %5.1f%% | %5.1f | %5.1f | %4.1f/%4.1f/%4.1f\\n","""
new_after = """            char tpath[128];
            const char* tag = ((cs.flags & kFlagWave0Self) == 0u) ? "1d_d2_faste0"
                            : ((cs.flags & kFlagFastW1E0) ? "1d_w0_d2_faste0" : "1d_w0_d2_pacedw16");
            std::snprintf(tpath, sizeof(tpath), "/tmp/tilexr/cbh_d2_probe/gsw_ideal_%s_trace.json", tag);
            dump_chrome_trace(tpath, h_telem, cs.name);
            std::printf("  DUMPED %s (last_2pt=%.2f us, events_aic0=%u, events_disp0=%u)\\n",
                        tpath, v_2pt.back(), h_telem.trace_cnt[0], h_telem.trace_cnt[63]);
""" + old_after
assert old_after in h
h = h.replace(old_after, new_after, 1)

open("gsw_ideal_host.cpp", "w", encoding="utf-8").write(h)
print("Trace Wave0 instrumentation patched OK")
