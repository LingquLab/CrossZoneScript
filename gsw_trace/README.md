# gsw_ideal (TileXR feat/gsw-ideal @ 11fcacb8) Trace

- 硬件与条件：Ascend 950DT（177.31.28.1 空闲 NPU 1），`F=1`（`H=5120, I=2304, L=6, T=1024`, 56 blocks = `507.34 GFLOPs`），Cold L2 `256 MiB` flush。
- 包含文件：
  - `chrome_trace_1d_stl_str_603us.json`：单调度最优（`1D-Stl+Str`, `3W/24A`, `W=14 GB/s`, `flags=0x3b8e`；`2pt p50 = 605.23 us`, 无打点版 `603.66 us`, `DispInit = 10.03 us`）
  - `chrome_trace_2d_rw_str_600us.json`：双调度最优（`2D-RW+Str`, `3W/24A`, `W=14 GB/s`, `flags=0x350e`；`2pt p50 = 599.95 us`, 无打点版 `599.60 us`, `DispInit = 9.45 / 8.52 us`）
- 可直接拖入 `ui.perfetto.dev` 或 `chrome://tracing` 查看 `0. Dispatcher`、`1. Pool G (32 AIC)`、`2. Pool W (16 AIV)`、`3. Pool S (15 AIV)` 四个分组。
