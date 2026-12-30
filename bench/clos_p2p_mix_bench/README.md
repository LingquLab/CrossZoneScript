# P2P CLOS URMA + MEM 混合发送带宽验证基准

用于验证在不同单卡总数据量（`total_bytes`）与搬运粒度（`chunk_bytes`）下，跨机 CLOS P2P 发送是否存在某个 MEM / URMA 分流比例，使并发混合发送带宽高于纯 URMA（0% MEM）和纯 MEM（100% MEM）。

## 实验架构

- **仅跨机 CLOS，不发 FullMesh**：2 节点同 Pod/超节点内跨机 P2P 1:1 配对（`node0[i] -> node1[i]`），支持单卡对单卡（`active_cards=1`）与 8 卡对 8 卡（`active_cards=8`）单向（`uni`）/ 双向（`bi`）对照。
- **分核并发（单次 launch 最多 56 AIV 核）**：
  - **URMA 核（默认 `16+8 = 24` 核，一核一 QP）**：16 个 6 口组 Shared QP + 8 个 2 口组 Shared QP，按 `3:1` 流量配比分配 URMA chunk；每核采用 2-stage 双缓冲 `MTE2 -> SIMT 构包 -> MTE3 -> Doorbell`，末尾单条 fenced CQE 排空。
  - **MEM 核（默认 `32` 核）**：采用独立 128 KiB UB scratch 与动态多槽流水（`<=16 KiB` 8 槽、`32 KiB` 4 槽、`64 KiB` 2 槽、`>64 KiB` 按 64 KiB ping-pong 切块），经 `MTE2 -> MTE3` 直接写入对端 `peerMems`。
  - 纯 URMA（`0%`）仅启动活跃 URMA 核，纯 MEM（`100%`）仅启动活跃 MEM 核，消除空核启动开销。
- **计时与校验**：
  - 使用 `TileXRClockSleepAt` 统一对齐起跑，每项默认 5 轮热身 + 10 轮采样，L2 cache 轮换工作集（>128 MiB），按最慢活跃发送卡的 ACL Event P50 计算总带宽（`GB/s/rank`，十进制 `1e9 B/s`）。
  - 同时记录每核系统周期，拆解输出 `kernel_p50_us`、`urma_p50_us`（`six_p50_us` / `two_p50_us`）、`mem_p50_us` 以及并发有效速率 `urma_eff_bw_gbps` / `mem_eff_bw_gbps`。
  - 接收端对整块接收区（URMA + MEM 写入同一远端 HBM 窗口）做逐 `uint64_t` 全量校验。

## 编译

在目标 Ascend A5 容器中（需具备 `bisheng` 及 `TileXR` 源码）：

```bash
source /usr/local/Ascend/ascend-toolkit/latest/set_env.sh

# 1. 构建并安装 TileXR SDK（如尚未安装）
cmake -S /path/to/TileXR -B build_tilexr \
  -DBUILD_TESTING=OFF -DTILEXR_BUILD_UNITEST=OFF -DTILEXR_BUILD_EP=OFF \
  -DTILEXR_BUILD_DIAGNOSTICS=ON -DTILEXR_DIAGNOSTICS_SOC_TYPE=Ascend950 \
  -DCMAKE_INSTALL_PREFIX="$PWD/tilexr_install"
cmake --build build_tilexr -j"$(nproc)" && cmake --install build_tilexr

# 2. 构建 clos_p2p_mix_bench
cmake -S clos_p2p_mix_bench -B build_bench \
  -DASCEND_HOME_PATH="$ASCEND_HOME_PATH" \
  -DTILEXR_ROOT=/path/to/TileXR \
  -DTILEXR_INSTALL="$PWD/tilexr_install"
cmake --build build_bench -j"$(nproc)"
```

> 运行时需确保 `libra.so` 具备 `RaCtxQpBind` 符号（如 CANN 9.2.0 运行库；容器若为 CANN 9.3 构建，运行时可将 CANN 9.2.0 `lib64` 置于 `LD_LIBRARY_PATH` 前列）。

## 运行方式

### 1. 生成粗扫 / 细扫清单

```bash
# Stage 1 粗扫（2 机 16 卡：同时测 1v1 与 8v8 单向）
python3 sweep.py gen --output cases_coarse_all.tsv \
  --active-cards 1,8 --directions uni \
  --volumes 512K,2M,8M,32M \
  --chunks 1K,4K,8K,16K,64K,256K \
  --ratios 0,20,40,50,60,80,100

# Stage 2 细扫（示例：针对粗扫发现的有效区间按 10% 步长细扫）
python3 sweep.py gen --output cases_fine.tsv \
  --active-cards 1,8 --directions uni \
  --volumes 512K,1M,2M,4M,8M \
  --chunks 2K,4K,6K,8K,12K,16K \
  --ratios 0,10,20,30,40,50,60,70,80,90,100
```

### 2. 两节点启动（节点 0 与节点 1 同时执行）

```bash
# 节点 0（--node-index 0）与节点 1（--node-index 1）
python3 run_2node.py \
  --binary build_bench/clos_p2p_mix_bench \
  --elf build_bench/clos_p2p_mix_kernel.o \
  --cases cases_coarse_all.tsv \
  --log-dir logs/coarse \
  --node-index "$NODE_INDEX" \
  --comm-ip "$NODE0_IPV4" --comm-port 29610 \
  --devices 0,1,2,3,4,5,6,7 \
  --six 16 --two 8 --mem-cores 32 --warmup 5 --samples 10
```

只测单卡对单卡（例如各节点仅用 NPU 7）时，将 `--devices 7` 且清单 `--active-cards 1` 即可。

### 3. 汇总分析

```bash
python3 sweep.py summarize --logs logs/coarse/rank0.log --output-dir results/coarse
```

生成 `results.csv` 与 `summary.md`，直接给出每组 `(数据量, 粒度)` 的纯 URMA、纯 MEM、最佳混合带宽、相对 `max(URMA, MEM)` 增益及 URMA/MEM 各自耗时与并发有效速率。
