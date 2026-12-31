# TileXR UnionsBench（A5 Pod MEM / URMA 双后端压测工具）

面向 Ascend 950DT（A5 Pod，支持 64P / 128P 及 `柜内:跨柜 = 1:1` 拓扑）的低时延通信带宽上限与 Unions 冲突边界压测工具，直接构建在 `libtile-comm.so` 与 `TileXRClockSync` 之上。

## 核心实现特征

1. **SIMD / SIMT 替代标量循环**：
   - `MEM` 引擎：大包走 2-Buffer Ping-Pong `MTE2→UB→MTE3` 流水（`EVENT_ID0/1` 交替轮转，零 `PipeBarrier<PIPE_ALL>`）；小包支持编译开启 `-DTILEXR_UNIONS_ENABLE_SIMT=ON` 启用 A5 `__simt_vf__` 多线程合并直写对比。
   - `URMA` 引擎：UB 连续预置批次 WQE 模板 + `Duplicate` SIMD 清零 + 可选 SIMT 并行填装变动字段 + SQ `head/tail/wqeCnt` 寄存器驻留，整批 $K$ 条 WQE 合并为 **1 次 `S_MTE3` + 1 次连续 `DataCopy` + 1 次 `MTE3_S` + 1 次 `st_dev` 敲门铃**，并按高水位懒回收 CQ。
   - **64P/128P 收端批量完成检测**：每条发送核/QP 写入接收端独占 64B CacheLine 槽（消除发端核间 `SyncAll`），接收专用核以 **1 次跨步 MTE2 `DataCopy` + 1 次 SIMD `ReduceMin<float>`** 扫描全员完成状态，未命中带 `2000-cycle` 退避。
2. **解耦流量配比与 QP 个数**：
   - 6 口与 2 口流量字节配比默认 `3:1`，QP 个数组合独立配置（典型档 `16+8`、`16+16`、`24+8`），并通过 `TileXRUDMAGetSharedQpPortCounts` 动态核验真实段边界；
   - 物理 SQ 状态按 `wqCtx->bufAddr` 去重，同时兼容小规模独占 QP 与大规模 Shared QP Profile v3；
   - 生成期与运行期双重守卫单 SQ 总 WQE 数 `<= 12000`，规避 `16384` CQ Wrap 边界。

## 构建步骤（A5 / Ascend 950 宿主机）

先完成 TileXR 核心库（以及可选 `TILEXR_BUILD_DIAGNOSTICS=ON` 时钟同步库）安装，再构建本工具：

```bash
source scripts/common_env.sh
cd tools/unions_bench

# 默认纯 SIMD + 多缓冲 MTE 构建
bash build.sh

# 可选：开启 A5 SIMT (__simt_vf__) 快速路径用于 Stage 0.1 延迟对比
TILEXR_UNIONS_ENABLE_SIMT=ON bash build.sh
```

构建产物位于 `tools/unions_bench/install/bin/tilexr_unions_bench`。

## 生成流表与运行示例

```bash
# 1. 生成 128P（2×64P）Stage 0 ~ Stage 5 全套流表
python3 scripts/gen_traffic_plans.py --stage all --backend BOTH --rank-size 128 --out-dir plans

# 2. 示例：运行 Stage 0 URMA 16+8（3:1 流量字节比，1:1 柜内+跨柜并发）
export TILEXR_ENABLE_UDMA=1
export TILEXR_UDMA_SHARED_QP_COUNT=24
export TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT=16
export TILEXR_COMM_ID="<rank0-ip>:12100"

mpirun -np 128 --hostfile hosts.txt \
  ./install/bin/tilexr_unions_bench \
    --plan plans/stage0/s0_urma_1to2_qp16p8_bytes3to1.plan \
    --output-dir results/s0_urma_16p8 \
    --enable-clock-sync \
    --verify

# 3. 稳态窗口旁路采单卡物理口带宽与 PFC 计数（严禁单机同时采 16 口）
bash scripts/sample_hccn_ports.sh snapshot 0 results/s0_urma_16p8/pfc_before_dev0.txt 1/0 1/1 1/2 1/3 1/5 1/6 0/1 0/2
bash scripts/sample_hccn_ports.sh bw       0 5000 results/s0_urma_16p8/bw_dev0.txt   1/0 1/1 1/2 1/3 1/5 1/6 0/1 0/2
bash scripts/sample_hccn_ports.sh snapshot 0 results/s0_urma_16p8/pfc_after_dev0.txt  1/0 1/1 1/2 1/3 1/5 1/6 0/1 0/2

# 4. 汇总所有 rank 的 Goodput、窗口重叠率与冲突边界判定
python3 scripts/analyze_results.py --result-dir results/s0_urma_16p8 --baseline-gbps 389.0
```
