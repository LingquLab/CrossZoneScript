#!/usr/bin/env python3
"""P3 Multi-Card Concurrent Coordinator (1 / 2 / 4 / 8 NPU cards with process-shared barrier)."""
import csv
import json
import os
import statistics
import subprocess
import sys
from pathlib import Path

RUN_DIR = Path("/mnt/sfsturbo/tilexr/workspaces/c00996840/runs/20261224_a5_h2d_d2h_mte_mem")
TMP_DIR = Path("/tmp/tilexr/c00996840/a5_mem_bench")


def affinity_numa(dev_id: int) -> int:
    return 3 if dev_id in (0, 1, 6, 7) else 1


def run_combo(bench_bin: str, combo_name: str, cards: list[int], mode: str, rows: list[dict]):
    n = len(cards)
    shm_path = str(TMP_DIR / f"p3_bar_{combo_name}_{mode}.shm")
    subprocess.run([bench_bin, "--suite", "p3_init_shm", "--dev", str(n), "--shm", shm_path], check=True)

    # Partition each NUMA node's 48 CPUs disjointly across participating cards on that NUMA
    numa_groups: dict[int, list[int]] = {}
    for d in cards:
        numa_groups.setdefault(affinity_numa(d), []).append(d)

    procs = []
    out_files = []
    for d in cards:
        nid = affinity_numa(d)
        grp = numa_groups[nid]
        idx = grp.index(d)
        per_card_cpus = 48 // len(grp)
        # Cap at 32 for 1-card to match P1/P2 baseline (12 for 4-card per NUMA)
        cpu_cnt = min(32, per_card_cpus)
        cpu_off = idx * per_card_cpus
        out_json = str(TMP_DIR / f"p3_{combo_name}_{mode}_dev{d}.json")
        out_files.append(out_json)
        p = subprocess.Popen([
            bench_bin, "--suite", "p3_worker",
            "--dev", str(d),
            "--cpu-offset", str(cpu_off),
            "--cpu-count", str(cpu_cnt),
            "--p3-mode", mode,
            "--shm", shm_path,
            "--out", out_json,
        ])
        procs.append((d, p))

    bad = []
    for d, p in procs:
        rc = p.wait(timeout=180)
        if rc != 0:
            bad.append((d, rc))
    if os.path.exists(shm_path):
        os.remove(shm_path)
    if bad:
        raise RuntimeError(f"P3 combo={combo_name} mode={mode} failed workers: {bad}")

    worker_data = [json.loads(Path(f).read_text(encoding="utf-8")) for f in out_files]
    n_samples = len(worker_data[0]["wall_us"])
    agg_wall_gbps = []
    agg_dev_gbps = []
    per_card_meds = []
    h2d_agg = []
    d2h_agg = []

    for wd in worker_data:
        if mode == "HETERO_BIDIR":
            cb = [wd["h2d_gbps"][i] + wd["d2h_gbps"][i] for i in range(n_samples)]
        else:
            cb = [wd["bytes_per_iter"] / (wd["dev_us"][i] * 1e3) for i in range(n_samples)]
        per_card_meds.append(statistics.median(cb))

    for i in range(n_samples):
        sum_bytes = sum(wd["bytes_per_iter"] for wd in worker_data)
        max_wall = max(wd["wall_us"][i] for wd in worker_data)
        max_dev = max(wd["dev_us"][i] for wd in worker_data)
        agg_wall_gbps.append(sum_bytes / (max_wall * 1e3))
        agg_dev_gbps.append(sum_bytes / (max_dev * 1e3))
        h2d_agg.append(sum(wd["h2d_gbps"][i] for wd in worker_data))
        d2h_agg.append(sum(wd["d2h_gbps"][i] for wd in worker_data))
        rows.append({
            "combo": combo_name,
            "cards": ";".join(str(c) for c in cards),
            "num_cards": n,
            "mode": mode,
            "sample_idx": i,
            "sum_bytes": sum_bytes,
            "max_wall_us": round(max_wall, 3),
            "max_dev_us": round(max_dev, 3),
            "agg_wall_gbps": round(agg_wall_gbps[-1], 3),
            "agg_dev_gbps": round(agg_dev_gbps[-1], 3),
            "sum_h2d_gbps": round(h2d_agg[-1], 3),
            "sum_d2h_gbps": round(d2h_agg[-1], 3),
        })

    agg_med = statistics.median(agg_wall_gbps)
    agg_min = min(agg_wall_gbps)
    agg_max = max(agg_wall_gbps)
    agg_p5 = sorted(agg_wall_gbps)[max(0, int(0.05 * (n_samples - 1)))]
    pc_med = statistics.median(per_card_meds)
    if mode == "HETERO_BIDIR":
        print(f"[P3 {combo_name:14s} {mode:13s}] cards={n} | AggWall={agg_med:6.2f} [{agg_min:6.2f},{agg_max:6.2f}] P5={agg_p5:6.2f} | "
              f"SumH2D={statistics.median(h2d_agg):6.2f} SumD2H={statistics.median(d2h_agg):6.2f} | PerCardMed={pc_med:5.2f} GB/s")
    else:
        print(f"[P3 {combo_name:14s} {mode:13s}] cards={n} | AggWall={agg_med:6.2f} [{agg_min:6.2f},{agg_max:6.2f}] P5={agg_p5:6.2f} | "
              f"AggDev={statistics.median(agg_dev_gbps):6.2f} | PerCardMed={pc_med:5.2f} GB/s")


def main():
    bench_bin = sys.argv[1]
    out_csv = Path(sys.argv[2]) if len(sys.argv) > 2 else (RUN_DIR / "p3_multicard.csv")
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    out_csv.parent.mkdir(parents=True, exist_ok=True)

    combos = [
        ("1c_npu0",       [0]),
        ("2c_same_numa3", [0, 1]),
        ("2c_cross_sock", [0, 2]),
        ("4c_sock1_n3",   [0, 1, 6, 7]),
        ("8c_full_node",  [0, 1, 2, 3, 4, 5, 6, 7]),
    ]
    modes = ["CPU_H2D_STNP", "MTE_D2H_E2E", "MTE_H2D_E2E", "HETERO_BIDIR", "DMA_H2D", "DMA_D2H"]

    rows: list[dict] = []
    for cname, cards in combos:
        print(f"\n--- P3 Combo: {cname} cards={cards} ---")
        for mode in modes:
            run_combo(bench_bin, cname, cards, mode, rows)

    with open(out_csv, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    print(f"P3_CSV_SAVED={out_csv} rows={len(rows)}")


if __name__ == "__main__":
    main()
