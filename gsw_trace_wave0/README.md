# gsw_ideal 1D-Stl+Str + Wave0 Trace (2026-12-31)

- 硬件与条件：Ascend 950DT（177.31.28.1 空闲 NPU 1），`F=1`（`H=5120, I=2304, L=6, T=1024`, 56 blocks = `507.34 GFLOPs`），Cold L2 `256 MiB` flush，单调度器最优配置 `1D-Stl+Str (3W/24A, W=14 GB/s)` + Wave-0 AIC 自主起跑（无 gap12）。
- 包含文件：
  - `chrome_trace_1d_wave0_faste0.json`：开启 `FastW1E0`（首 tile 启动 `0.14~1.30 us` 零阶梯，`1st_dur = 29.75 us` 因与全速 `W1[e0]` 争抢冷 L2/HBM，清洁版 `ACLp50 = 624.90 us`, `2ptp50 = 616.82 us` vs 基线 `ACLp50 = 624.67 us`, `2ptp50 = 604.15 us`）
  - `chrome_trace_1d_wave0_pacede0.json`：关闭 `FastW1E0`（`W1[e0]` 同走 `14 GB/s` 限速，首 tile `1st_dur` 回到 `25.62 us` 证明首波碰撞消失，但 `t=52~70 us` 等 `W1[e0]`，清洁版 `ACLp50 = 633.93 us`；若 `W=16 GB/s` 则 `ACLp50 = 624.33 us`）
- 可直接拖入 `ui.perfetto.dev` 或 `chrome://tracing` 查看。
