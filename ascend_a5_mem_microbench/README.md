# Ascend A5 单卡 HBM / L2 访存竞争微基准套件

> **目标**：单卡上用统一、无实现失真的微基准，把 MegaMoE Split32 Dispatch（基于 commit `8c5164f`）及 GMM1 交接中的每个关键访存路径逐一拆解，定量回答：
> 1. **到底是 HBM 还是 L2 拖慢？**
> 2. **多少核、多少实测带宽（GB/s）下开始出现拐点，拖慢多少 us？**
>
> 当前已实现 **Step 0、Step 1、Step 2、Step 4**，并已为后续补充 **Step 3（接收端轮询 QPS 拐点）** 和 **Step 5（`topk_weights` 24 KiB & 多核原子标尺）** 预留好独立头文件与枚举槽位。

---

## 一、目录与文件结构

```text
ascend_a5_mem_microbench/
├── README.md                     # 本说明：防实现失真红线、编译运行、表格字段解读
├── build.sh                      # CANN 9.2.1 (dav-3510) 一键编译脚本（无需 TileXR）
├── run_suite.py                  # A5 单列 npu-smi 检空 + 执行 + 生成 CSV & Markdown 报告
├── include/
│   ├── bench_common.hpp          # Host/Device 共享 ABI、几何常量、探针/模式枚举（含 Step 3/5 槽位）
│   ├── device_primitives.hpp     # 跨 AIC/AIV 硬件原语、零 GM 噪声 t_go 同步屏障
│   ├── interferers.hpp           # 5 类标准流水干扰探针（Probe A/B/C/D/N），带实时带宽回传
│   ├── step0_calib.hpp           # Step 0a 探针真实 GB/s 标定 + Step 0b L2 有效容量拐点
│   ├── step1_topk_bcast.hpp      # Step 1a/1b 48 KiB topk_idx 同址 vs 异址 × 冷/热 L2 × 探针 A/C/D
│   ├── step2_bind_overlap.hpp    # Step 2a/2b 34 次 bind 标量读 vs MTE2+VF 重叠 & 1-warp asc_ldcg 对照
│   ├── step4_x1_handoff.hpp      # Step 4a/4b 128 行搬运(3-stage COPY_ROWS=4) + Step 4c AIV→AIC 交接算总账
│   ├── step3_poll_stub.hpp       # [预留] Step 3 接收端轮询频率拐点
│   └── step5_misc_stub.hpp       # [预留] Step 5 topk_weights & 多核原子标尺
├── kernels/
│   └── mem_microbench.asc        # 单一 __mix__(1, 2) 入口（32 AIC + 64 AIV）+ l2_flush_kernel
└── host/
    └── mem_microbench_host.cpp   # 单卡 ACL Runner：冷 L2 刷洗、统计分位与核极差、输出标准 CSV
```

---

## 二、防“实现影响”的 7 条硬设计红线

为了确保测出来的完全是 **A5 硬件真实 HBM/L2 行为**，而非微基准自身写得不好：

1. **探针自身满速流水 + 实时带宽回传**：探针 A/B/C/D/N 全部采用 `2-stage × 64 KiB` ping-pong 流水（精确 1:1 `PipeEvent` `notify/wait`，循环内绝不用 `PIPE_ALL`，每 8 块才查一次停止标记）；每一行结果都打印本轮干扰池实测到的 **`int_bw_gbps`**，一眼验证干扰是否真打上去了。
2. **零总线噪声 `t_go` 同步起跑**：干扰核先预热满载并置位 `int_ready_cnt` → 末位 DUT 核设 `t_go = now + 15000` → 所有 DUT 核在起跑前**仅自旋读核内 `now_cycle()`（0 次 GM/L2 流量）** → 同步开枪；全部 DUT 核写 `dut_done_cnt` 后干扰核才退出，保证干扰 100% 覆盖测量窗。
3. **真实冷 L2 冲刷**：凡是 `cold_l2=1` 的用例，每轮测量前均独立启动 `l2_flush_kernel`（64 AIV 用 `NORMAL_FIRST_VICTIM` 扫 256 MiB 独立缓冲区）彻底洗空 L2。
4. **物理核池完全隔离**：DUT AIV 固定在 `aiv [0..31]`，干扰 AIV 固定在 `aiv [32..63]`，AIC 消费者固定在 `aic [0..31]`，零核共享；所有输出槽位按 `64 B` 对齐隔离，零 False Sharing。
5. **1:1 复现 `8c5164f` 真实几何与指令**：
   - Step 1：`48 KiB` MTE2 `NORMAL_FIRST_VICTIM`；
   - Step 2：1024-thread SIMT UB 扫描 + `2 × 128 B CompactChannelSim`（28 缓存标量读）+ `6 × asc_load_dev`；
   - Step 4a/4b：`128 行 × 5280 B`、3-stage `COPY_ROWS=4`、`NOTALLOC_DROP` 读 + 双 stride `asc_copy_ub2gm_align` 写；
   - Step 4c：AIC 20 K-step `copy_gm_to_l1 (128×256)` + `copy_gm_to_l1_mx`（精确对齐 `gmm_kernel.hpp:499`）。
6. **严防 DCE 与事件泄漏**：所有标量读累加至 `sink` 在计时后写入；全部 ping-pong / 3-stage 管道退出前严格 1:1 消费完所有 `PipeEvent` token；AIC 侧带防 DCE 的 `MixCube` stub，保证编译为真实 `MIX 1:2` ELF；跨 AIC/AIV 原子一律使用 `__builtin_cce_atom_add_G_u32`。
7. **上卡前自动检空**：`run_suite.py` 用 Ascend A5 单列 `npu-smi info` 正则检查目标卡无残留 `train.py` 或他人作业（避免 M12 假退化）。

---

## 三、编译与运行（供绿区 / 其他测试对话直接执行）

```bash
# 1. 加载 CANN 9.2.1 环境
source /usr/local/Ascend/cann-9.2.1/set_env.sh

# 2. 编译（默认自动查找同级目录的 DeepGEMM-Ascend-dispatch-32core/deep_gemm/include，
#    也可通过第 2 个参数或 DEEPGEMM_INCLUDE_DIR 指定）
cd /path/to/ascend_a5_mem_microbench
chmod +x build.sh run_suite.py
./build.sh .build /path/to/DeepGEMM-Ascend-dispatch-32core/deep_gemm/include

# 3. 跑全套 Step 0 + 1 + 2 + 4（或在空闲卡 NPU 0 上分步跑 --step 0 / 1 / 2 / 4）
python3 run_suite.py --device 0 --step all --trials 15
```

跑完后会在 `results/` 下自动生成：
- `a5_mem_bench_stepall_<ts>.csv`（完整原始 CSV）
- `a5_mem_bench_stepall_<ts>.md`（格式化 Markdown 表格，直接贴回对话即可联合分析）

---

## 四、标准跑数表格格式与 `AuxA` / `AuxB` 字段说明

| 字段 | 含义 |
| :--- | :--- |
| `Case` / `DUT核` / `模式` / `冷L2` | 实验名称、被测核数、访存/Store 模式、是否执行 256 MiB 冷 L2 冲刷 |
| `干扰探针` / `干扰核` / `干扰实测(GB/s)` | 同期运行的干扰探针及**本轮实测聚合带宽（GB/s）**（验证干扰真打满） |
| `p50(us)` / `p95(us)` / `核极差(us)` | 多轮墙钟延迟分位 + 单轮内最慢核与最快核之差（定位尾抖/Bank 热点） |
| `DUT带宽(GB/s)` | 被测路径折合有效带宽（Step 4a/4b 为 R+W 双向带宽） |
| `AuxA(us)` / `AuxB(us)` | **Step 2a/2b (`mode=0`)**：`AuxA = bind 耗时`，`AuxB = 等 PIPE_V 剩余耗时`（**`AuxB > 0` 说明 bind 被完全隐藏！**）；**(`mode=2`)**：`AuxA = 28 缓存读`，`AuxB = 6 串行 asc_load_dev`。<br>**Step 4c (`sub_mode=0`)**：`AuxA = 生产端 AIV 搬运耗时`，`AuxB = 消费端 AIC 读耗时`；**(`sub_mode=1` Prefetch1)**：`AuxA = AIC0 首次预取耗时`，`AuxB = 其余 AIC 并发复用耗时` |
| `Δ(us)` / `掉速(%)` | 相对同组无干扰基线（或 `N=1` / `K=4` 基线）的绝对增时与掉速百分比 |
