import glob
import io
import json
import pathlib
import statistics
import subprocess
import sys
import tarfile

SSH = r"C:\Windows\System32\OpenSSH\ssh.exe"
CFG = r"C:\Users\d00943142\.ssh\config_ma_4f641ec7"
RUN_ROOT = "/mnt/sfsturbo/tilexr/workspaces/hapi-dhp/runs/20261223_sh_faststart_9081ac5"
ARCHIVE_ROOT = pathlib.Path(r"D:\project\moegaMoePod\测试结果\优化记录")

CASES = [
    (54, "base_9081ac5_disp_16S16C", "54_20261223_full5-trunk-9081ac5-disp-16S16C_ep64_bs1024_L6_F1_32G16W16D16S16C",
     "EP64, L6, P6, F1, 16W16D16S16C, `opt23`",
     "`codex/megamoe-pooled-dev` (`9081ac5`)",
     "最新主干 `9081ac5` 基线（含 PR#17 Combine Stage 5A-10C，`--shared-emit dispatch`）"),
    (55, "fast_9081ac5_swiglu_16S16C", "55_20261223_full5-sh-swiglu-9081ac5-16S16C_ep64_bs1024_L6_F1_32G16W16D16S16C",
     "EP64, L6, P6, F1, 16W16D16S16C, `opt23`",
     "`codex/megamoe-swiglu-shared-faststart` (`9081ac5`+sh)",
     "共享专家发射由 Dispatch 移交至 SwiGLU + `S_SharedEmit` 打点（`--shared-emit swiglu`，对标 `#54`）"),
    (56, "base_9081ac5_disp_12W8S28C", "56_20261223_full5-trunk-9081ac5-disp-12W8S28C_ep64_bs1024_L6_F1_32G12W16D8S28C",
     "EP64, L6, P6, F1, 12W16D8S28C, `opt23`",
     "`codex/megamoe-pooled-dev` (`9081ac5`)",
     "最新主干 `9081ac5` 最优核配基线（`12W16D8S28C`，`--shared-emit dispatch`，对标 `#53`）"),
    (57, "fast_9081ac5_swiglu_12W8S28C", "57_20261223_full5-sh-swiglu-9081ac5-12W8S28C_ep64_bs1024_L6_F1_32G12W16D8S28C",
     "EP64, L6, P6, F1, 12W16D8S28C, `opt23`",
     "`codex/megamoe-swiglu-shared-faststart` (`9081ac5`+sh)",
     "最优核配 + 共享专家移交 SwiGLU + `S_SharedEmit` 打点（`12W16D8S28C`，对标 `#56`）"),
]


def pull_dir(case_name, dst_dir):
    dst_dir.mkdir(parents=True, exist_ok=True)
    remote = f"cd {RUN_ROOT}/{case_name}/profile && tar czf - profile_cluster_summary.json chrome_trace_*.json"
    r = subprocess.run(
        [SSH, "-F", CFG, "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "ma4-w1", remote],
        capture_output=True,
        timeout=120,
    )
    if r.returncode != 0:
        raise RuntimeError(f"tar pull failed for {case_name}: {r.stderr.decode('utf-8','replace')[:300]}")
    with tarfile.open(fileobj=io.BytesIO(r.stdout), mode="r:gz") as tf:
        tf.extractall(dst_dir)
    return sorted(p.name for p in dst_dir.iterdir() if p.is_file())


def analyze_trace(trace_path):
    evs = json.load(open(trace_path, encoding="utf-8")).get("traceEvents", [])
    envs = {}
    for pid, label in [(0, "D"), (1, "W"), (2, "G"), (3, "S"), (4, "C")]:
        xs = [e for e in evs if e.get("ph") == "X" and e.get("pid") == pid and e.get("name") == "pool_envelope"]
        if xs:
            envs[label] = {
                "min_ts": round(min(e["ts"] for e in xs), 2),
                "p50_ts": round(statistics.median(e["ts"] for e in xs), 2),
                "max_ts": round(max(e["ts"] for e in xs), 2),
                "max_end": round(max(e["ts"] + e["dur"] for e in xs), 2),
            }

    d_entry = envs["D"]["min_ts"] if "D" in envs else 0.0
    g_entry = envs["G"]["min_ts"] if "G" in envs else 0.0

    def ev_stat(name, pid, ref=0.0):
        xs = [e for e in evs if e.get("ph") == "X" and e.get("pid") == pid and e.get("name") == name]
        if not xs:
            return None
        ts0 = min(e["ts"] for e in xs)
        ts1 = max(e["ts"] + e["dur"] for e in xs)
        durs = [e["dur"] for e in xs]
        return {
            "n": len(xs),
            "ts0": round(ts0, 2),
            "rel0": round(ts0 - ref, 2),
            "end": round(ts1, 2),
            "rel_end": round(ts1 - ref, 2),
            "mean": round(sum(durs) / len(durs), 2),
        }

    # Compute AIC valleys (5us buckets between first G tile and last G tile) and inter-tile gaps
    g_tiles = [e for e in evs if e.get("ph") == "X" and e.get("pid") == 2 and e.get("name") in ("SharedGMM1", "SharedGMM2", "GMM1", "GMM2")]
    by_tid = {}
    for e in g_tiles:
        by_tid.setdefault(e["tid"], []).append((e["ts"], e["ts"] + e["dur"]))
    gaps = []
    for tid, segs in by_tid.items():
        segs.sort()
        for i in range(1, len(segs)):
            g = segs[i][0] - segs[i - 1][1]
            if g >= 0:
                gaps.append(g)
    gaps.sort()
    gap_p50 = round(gaps[len(gaps) // 2], 2) if gaps else 0.0
    gap_p90 = round(gaps[int(len(gaps) * 0.9)], 2) if gaps else 0.0

    dead_valleys = 0
    half_empty = 0
    if g_tiles:
        t_start = min(e["ts"] for e in g_tiles)
        t_end = max(e["ts"] + e["dur"] for e in g_tiles)
        t = t_start + 5.0
        while t < t_end - 5.0:
            active = 0
            for tid, segs in by_tid.items():
                for s0, s1 in segs:
                    if s0 <= t <= s1:
                        active += 1
                        break
            if active == 0:
                dead_valleys += 1
            elif active < 16:
                half_empty += 1
            t += 10.0

    s_slices = [e["dur"] for e in evs if e.get("ph") == "X" and e.get("pid") == 3 and e.get("name") == "S_Slice"]
    s_sl_mean = round(sum(s_slices) / len(s_slices), 2) if s_slices else 0.0

    return {
        "envs": envs,
        "D_Shared": ev_stat("SharedBlockEmit", 0, d_entry),
        "D_Stage0": ev_stat("Stage0Reset", 0, d_entry),
        "D_Route": ev_stat("FusedRouteMetaCount", 0, d_entry),
        "D_SendBatch": ev_stat("SendPayloadBatch", 0, d_entry),
        "D_RecvPlan": ev_stat("RecvPlanEmit", 0, d_entry),
        "D_RecvX": ev_stat("RecvXReadyPub", 0, d_entry),
        "S_Shared": ev_stat("S_SharedEmit", 3, envs.get("S", {}).get("min_ts", 0.0)),
        "G_Sh1": ev_stat("SharedGMM1", 2, g_entry),
        "G_Sh2": ev_stat("SharedGMM2", 2, g_entry),
        "G_G1": ev_stat("GMM1", 2, g_entry),
        "G_G2": ev_stat("GMM2", 2, g_entry),
        "gap_p50": gap_p50,
        "gap_p90": gap_p90,
        "dead": dead_valleys,
        "half": half_empty,
        "s_sl_mean": s_sl_mean,
    }


def main():
    index_rows = []
    for idx, cname, dirname, cfg_col, branch_col, desc_col in CASES:
        dst = ARCHIVE_ROOT / dirname
        files = pull_dir(cname, dst)
        cs = json.load(open(dst / "profile_cluster_summary.json", encoding="utf-8"))
        ranks = cs["ranks"]

        def mean_p50_max(key):
            vals = [r[key] for r in ranks if key in r]
            vals.sort()
            return (round(sum(vals) / len(vals), 2), round(vals[len(vals) // 2], 2), round(vals[-1], 2))

        r0_trace = sorted(dst.glob("chrome_trace_rank0_*.json"))[0]
        sl_trace = sorted(dst.glob("chrome_trace_slowest_*.json"))[0]
        t_r0 = analyze_trace(r0_trace)
        t_sl = analyze_trace(sl_trace)

        wall = mean_p50_max("total_wall_us")
        d_end = mean_p50_max("d_end_us")
        d_rt = mean_p50_max("d_first_routed_x_us")
        d_send = mean_p50_max("d_send_env_us")
        d_copy = mean_p50_max("d_recv_copy_us")
        w_end = mean_p50_max("w_end_us")
        g_end = mean_p50_max("g_end_us")
        g_busy = mean_p50_max("g_busy_mean_us")
        g_t0 = mean_p50_max("g_first_tile_us")
        g_g2 = mean_p50_max("g_first_gmm2_us")
        g_sh = mean_p50_max("g_shared_mean_us")
        g_g1 = mean_p50_max("g_gmm1_mean_us")
        g_g2m = mean_p50_max("g_gmm2_mean_us")
        g_actw = mean_p50_max("g_act_wait_mean_us")
        g_util = mean_p50_max("g_aic_util_pct")
        s_util = mean_p50_max("s_util_pct")
        s_shx = mean_p50_max("s_first_shared_x_us")
        s_shm = mean_p50_max("s_shared_emit_mean_us")
        c_red = mean_p50_max("gap_c_reduce_us")
        c_data = mean_p50_max("c_data_done_us")
        r0_g_end = round(ranks[0]["g_end_us"], 1)

        print(f"=== #{idx} {cname} (files={len(files)}) ===")
        print(f"  CLUSTER(mean/p50/max): wall={wall} D_end={d_end} D_first_rt_x={d_rt} D_send={d_send} D_copy={d_copy}")
        print(f"  GMM(mean/p50/max):     G_end={g_end} G_busy={g_busy} G_util={g_util} G_first_tile={g_t0} G_first_g2={g_g2}")
        print(f"  GMM_SUB(mean/p50/max): Sh={g_sh} G1={g_g1} G2={g_g2m} act_wait={g_actw}")
        print(f"  SWIGLU/C(mean):        S_util={s_util[0]}% S_sl={t_r0['s_sl_mean']}us S_sh_x={s_shx[0]}us S_sh_dur={s_shm[0]}us C_data={c_data[0]} C_red={c_red[0]}")
        print(f"  R0_ENVS: D={t_r0['envs'].get('D')} G={t_r0['envs'].get('G')} S={t_r0['envs'].get('S')}")
        print(f"  R0_D:    Sh={t_r0['D_Shared']} St0={t_r0['D_Stage0']} Rt={t_r0['D_Route']} SendB={t_r0['D_SendBatch']} RecvX={t_r0['D_RecvX']}")
        print(f"  R0_S_G:  S_Sh={t_r0['S_Shared']} G_Sh1={t_r0['G_Sh1']} G_Sh2={t_r0['G_Sh2']} G_G1={t_r0['G_G1']} G_G2={t_r0['G_G2']}")
        print(f"  SL_ENVS: D={t_sl['envs'].get('D')} G={t_sl['envs'].get('G')} S={t_sl['envs'].get('S')}")
        print(f"  SL_D:    Sh={t_sl['D_Shared']} St0={t_sl['D_Stage0']} Rt={t_sl['D_Route']} SendB={t_sl['D_SendBatch']} RecvX={t_sl['D_RecvX']}")
        print(f"  SL_S_G:  S_Sh={t_sl['S_Shared']} G_Sh1={t_sl['G_Sh1']} G_Sh2={t_sl['G_Sh2']} G_G1={t_sl['G_G1']} G_G2={t_sl['G_G2']}")

        note = (
            f"64卡双epoch PASS; `S_SharedEmit`={t_r0['S_Shared']['n'] if t_r0['S_Shared'] else 0}, "
            f"`D_Shared`={t_r0['D_Shared']['n'] if t_r0['D_Shared'] else 0}, "
            f"`C_red={c_red[0]:.1f}us`, `C_data={c_data[0]:.1f}us`"
        )
        row = (
            f"| **{idx}** | **`{dirname}`** | **{cfg_col}** | **{branch_col}** | **{desc_col}** | "
            f"**{wall[0]:.1f}** | {d_end[0]:.1f} | **{w_end[0]:.1f}** | "
            f"**{g_end[0]:.1f} / {g_busy[0]:.1f}** *(r0: {r0_g_end:.1f})* | "
            f"p50/p90=`{t_r0['gap_p50']:.2f}/{t_r0['gap_p90']:.2f}`, 死谷 `{t_r0['dead']}`, 半空 `{t_r0['half']}`, "
            f"`S_sl={t_r0['s_sl_mean']:.2f}us`, `S_util={s_util[0]:.1f}%` | **{note}** |"
        )
        index_rows.append((idx, row))

    # Update INDEX.md idempotently
    idx_path = ARCHIVE_ROOT / "INDEX.md"
    lines = idx_path.read_text(encoding="utf-8").splitlines()
    # Remove any prior rows 54..57 if re-run
    lines = [ln for ln in lines if not any(ln.startswith(f"| **{n}** |") for n in (54, 55, 56, 57))]
    insert_pos = None
    for i, ln in enumerate(lines):
        if ln.startswith("| **53** |"):
            insert_pos = i + 1
            break
    if insert_pos is None:
        raise RuntimeError("Could not find row 53 in INDEX.md")
    for offset, (_, row) in enumerate(index_rows):
        lines.insert(insert_pos + offset, row)
    idx_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("INDEX_UPDATED_OK (54..57)")


if __name__ == "__main__":
    main()
