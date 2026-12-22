# MegaMoE v2 `BS=1024` 性能优化与打点记录总表

> **目录规范**：`<序号>_<YYYYMMDD>_<阶段标签>_<规模>_bs<BS>_L<L>_F<F>_<核配比>/`  
> 每个目录包含：带配置后缀的 Perfetto Trace JSON（可直接拖入 `ui.perfetto.dev` 对比）、`profile_cluster_summary.json`（及早期目录的 `NOTES.md`）。  
> **规则**：后续每次新增打点/实测必须同步追加本表，并标明**代码分支 + Commit/Patch + 具体修改内容**，避免历史 trace 无法溯源。

---

## 一、代码分支与版本演进速查

| 版本代号 | 仓库分支 | Commit / Patch 基线 | 核心修改内容 |
|---|---|---|---|
| `ep32-ref` | `codex/megamoe-pooled-dev` (历史快照) | 外部初始 EP32 基准 | 初始 EP32 `L=12, F=0` 打点基线 |
| `f8e1494` | `origin/codex/megamoe-pooled-dev` | `f8e1494` (PR #14 合入后) | 上游基准：含 Dispatch 快启动/Wave-0 优先/6+2 QP + CANN 9.2.2/GCC 12 |
| `5832b99` | `codex/megamoe-gmm-opt-swiglu-trace` | `5832b99` (基于 `f8e1494`) | Pool W/G 细粒度打点、`--gmm-opt 23`（Opt-3/4 + `AIC 0` 专核调度 + Pool W `W1` 优先 + 修复 `try_claim_tile` stale `job_tail`） |
| `5121114` | `codex/megamoe-gmm-opt-swiglu-trace` | `5121114` (已推远端) | 在 `5832b99` 上新增 SwiGLU 6 阶段硬件周期打点（`S_WaitPlan`/`S_WaitGU`/`S_Slice`/`S_RowAlpha`/`S_TilePipe`/`S_RetirePub`/`S_CheckoutEnd`）及全 5 池 Perfetto 导出 |
| `opt2` *(实验)* | `codex/megamoe-gmm-opt-swiglu-trace` | `5121114 + our_opt2.patch` *(未合入)* | `ShapeCache` + mid-tile Opt-4 提前 `flush_pending` + `2-tile batch claim`（实验发现 `batch_n=2` 会造成“一小一大”交替空泡与 `fix_out` 增加，后续已撤销） |
| `opt3` *(实验)* | `codex/megamoe-gmm-opt-swiglu-trace` | `5121114 + our_opt3.patch` *(已演进至 `32490cc`)* | 修复 3 处 64P 串行 DDR 扫描冻结（`W0` 86-load→4-load 单字错误标记+增量轮询；`AIC 0` 69-load `PeerAbort` 改 4 槽轮询+推迟 `force_abort`；`PlanReady[76]` 改 8 槽滑动窗口）+ 撤销 `batch_n=2` + In-Flight Tile Prefetch（藏入 `Mte2Retire`）+ 先原子后读 metadata & `last_meta_seq` 缓存 |
| `opt4` *(实验)* | `codex/megamoe-gmm-opt-swiglu-trace` | `5121114 + our_opt4.patch` *(已回退 `lead_w1_exp`)* | 在 `opt3` 上叠加 `2-way stagger` + `idle_diag` 精确空闲分类 + `lead_w1_exp` 强插队（实验证实 `2-way stagger` 彻底消除 90 us Shared 空泡，但 `lead_w1_exp` 因 Dispatch 到 `d_end` 才发 `ExpertBlockCount` 反而增加 `WaitW1` 空等） |
| **`32490cc`** *(当前最优)* | **`codex/megamoe-gmm-opt-swiglu-trace`** | **`32490cc`** (基于 `5121114`) | **`opt3` + `2-way stagger` + `idle_diag`（回退 `lead_w1_exp`）**：64P `F=1` 全程 **0 死空谷、0 半空窗**，`G_end` 降至 `751.7 us`（64卡均值 `766.1 us`），`total_wall` 降至 `1693.1 us` |

---

## 二、全量打点与实测记录总表（`00 ~ 19`）

> 所有 `08 ~ 19` 的 64P 实测均在 ModelArts 8 机 64 卡 `a5-e` 集群（`ma-job-7fbb3c25-9e50-4d3d-bed9-3e20cdfb7923`，`CANN 9.2.2`，`cold_l2=1`，`--verify 1` 双 epoch 335,544,320 元素 `global_max_rel=0.003891 PASS`）上采集。指标中 `total_wall / D_end / W_end / G_end` 为集群均值（括号内注明 `rank0` 或特殊项）。

| 序号 | 目录名 | 集群 & 配置 | 分支 & Commit/Patch | 相对改动点 | `total_wall` (us) | `D_end` (us) | `W_end` (us) | `G_end` / `G_busy` (us) | `rank0` 空泡摘要 (`gap p50/p90`, 死谷`<=8`/半空`<=18`) | 结论 |
|---:|---|---|---|---|---:|---:|---:|---|---|---|
| 00 | `../打点结果` *(参考)* | EP32, BS1024, L12, F0, 16W16D16S16C | `megamoe-pooled-dev` 早期快照 | 无（问题初始现场） | 1415.6 | 547.0 | 871.0 | 956.0 / 594.8 *(62.2%)* | `g1_to_g1` p50=2.96, 4 处大空谷 | 定位 EP32 下 AIC 利用率仅 ~60%，波间存在明显空泡 |
| 01 | `01_20261221_wg-trace-baseline_ep8_bs1024_L12_F0_32G16W16D16S16C` | 蓝区 EP8 (`a5-31211`), L12, F0, 16W16D16S16C, `opt0` | `5832b99` 前置 (`opt0`) | 加 W/G 细粒度打点，不启用优化 | 1271.9 | 668.4 | 906.4 | 990.3 / 599.6 | `FixSync=2.95us`, `W1_lag=13.7/35.3` | 实锤 EP8 双根因：`AIC 0` 兼职计算冻结调度 + `L=12` D 供粮慢 |
| 02 | `02_20261221_wg-trace-baseline_ep8_bs1024_L6_F0_32G16W16D16S16C` | 蓝区 EP8, L6, F0, 16W16D16S16C, `opt0` | `5832b99` 前置 (`opt0`) | 同 `01`，切 `L=6` 对照 | 1277.1 | 443.4 | 679.5 | 856.6 / 585.4 | `FixSync=2.98us`, `W1_lag=13.3/23.9` | `L=6` 下 D 快 225us、G 快 134us，但 `FixSync` 3us 与 `AIC 0` 冻结仍在 |
| 03 | `03_20261221_wg-trace-aiv24w_ep8_bs1024_L12_F0_32G24W8D8S24C` | 蓝区 EP8, L12, F0, `24W8D8S24C`, `opt0` | `5832b99` 前置 (`opt0`) | 测试给 Pool W 增配到 24 核 | 1270.7 | 676.6 | 947.2 | 1024.7 / 610.5 | W 70% 时间在等 `WFree` | 反证给 W 加核无收益，瓶颈不在 W 核数 |
| 04 | `04_20261221_gmm-opt23-v2_ep8_bs1024_L12_F0_32G16W16D16S16C` | 蓝区 EP8, L12, F0, 16W16D16S16C, `opt23` | `codex/megamoe-gmm-opt-swiglu-trace` (`5832b99`) | Opt-3/4 + `AIC 0` 专核 + W1 优先 + 修 stale `job_tail` | 1256.0 | 666.7 | 877.0 | 928.5 / 520.1 | `FixSync=0.46us` (-84%), `W1_lag=4.0/8.6` | 不动 D/C，`G_end -61.8us`，`G_busy -79.5us` |
| 05 | `05_20261221_gmm-opt23-v2_ep8_bs1024_L6_F0_32G16W16D16S16C` | 蓝区 EP8, L6, F0, 16W16D16S16C, `opt23` | `codex/megamoe-gmm-opt-swiglu-trace` (`5832b99`) | 同 `04`，`L=6` | 1251.6 | 441.5 | 654.9 | 792.4 / 502.7 | `FixSync=0.48us`, 71% 隐藏进下一 tile | `G_end` 压入 800us 内（`-64.2us`） |
| 06 | `06_20261222_full5-swiglu-trace_ep8_bs1024_L12_F0_32G16W16D16S16C` | 蓝区 EP8, L12, F0, 16W16D16S16C, `opt23` | `codex/megamoe-gmm-opt-swiglu-trace` (`5121114`) | 新增 SwiGLU 6 阶段打点与全 5 池导出 | 1244.1 | 672.4 | 883.5 | 934.5 / 522.1 | `S_Slice=7.11us`, `S_util=22.4%` | 证实 SwiGLU 极轻（仅 22% 利用率），可安全省核 |
| 07 | `07_20261222_full5-swiglu-trace_ep8_bs1024_L6_F0_32G16W16D16S16C` | 蓝区 EP8, L6, F0, 16W16D16S16C, `opt23` | `codex/megamoe-gmm-opt-swiglu-trace` (`5121114`) | 同 `06`，`L=6` | 1226.9 | 443.9 | 647.2 | 796.8 / 503.5 | `S_Slice=7.04us`, `ActWait=0.01us` | SwiGLU 无瓶颈，`S_util=26.4%` |
| 08 | `08_20261222_full5-opt23-swiglu_ep64_bs1024_L6_F1_32G16W16D16S16C` | **EP64**, L6, **F1**, 16W16D16S16C, `opt23` | `codex/megamoe-gmm-opt-swiglu-trace` (`5121114`) | 首次 64P 实测（对比主干 `f8e1494` `1851 / G=870`） | 1828.9 | 431.2 | 700.0 | 811.4 / 589.9 *(r0:806.7)* | p50/p90=`2.13/7.40`, 死谷 **3处**(归0), 半空 **79us** | 较主干 `G_end -59us`，但暴露 Shared 断层与 450/498us 死空谷 |
| 09 | `09_20261222_full5-opt23-tradeoff_ep64_bs1024_L6_F1_32G12W16D8S28C` | **EP64**, L6, **F1**, `12W16D8S28C`, `opt23` | `codex/megamoe-gmm-opt-swiglu-trace` (`5121114`) | AIV 省核给 Combine（`12W+8S+28C`） | 1651.9 | 427.4 | 882.4 | 944.1 / 604.7 | `ActWait=21.4us`, `W_end +182us` | 整算子降 `199us`，但确认 `12W`/`8S` 触及瓶颈 |
| 10 | `10_20261222_full5-opt23-swiglu_ep64_bs1024_L6_F0_32G16W16D16S16C` | **EP64**, L6, **F0**, 16W16D16S16C, `opt23` | `codex/megamoe-gmm-opt-swiglu-trace` (`5121114`) | 64P `F=0` 默认分核基线 | 1630.2 | 413.3 | 669.0 | 776.4 / 499.7 *(r0:781.2)* | p50/p90=`2.00/7.09`, 死谷 **1处**(18us 归0), 半空 **73us** | `447..465us` 存在明显 Wave-0→Wave-1 归零空谷 |
| 11 | `11_20261222_full5-opt23-tradeoff_ep64_bs1024_L6_F0_32G12W16D8S28C` | **EP64**, L6, **F0**, `12W16D8S28C`, `opt23` | `codex/megamoe-gmm-opt-swiglu-trace` (`5121114`) | `F=0` 下省核给 Combine | 1576.0 | 408.3 | 848.3 | 910.0 / 508.8 | `gap_c_reduce 139.6→86.4us` | 整算子降 `54us`，同样 `W_end` 明显拉长 |
| 12 | `12_20261222_full5-opt23-midfix-batch_ep64_bs1024_L6_F1_32G16W16D16S16C` | **EP64**, L6, **F1**, 16W16D16S16C, `opt23` | `5121114 + our_opt2.patch` | `ShapeCache` + mid-tile Opt-4 提前 flush + `batch_n=2` | 1726.8 | 425.4 | 687.4 | 796.1 / 592.4 *(r0:780.9)* | p50/p90=`1.87/8.34`, 死谷 0, 半空 **75us**(min=0), `fix_out=187` | `total_wall -102us`、`Sh1` 延迟 `-83%`，但 `batch_n=2` 造成“一小一大”交替空泡，且 90/475us 半空仍在 |
| 13 | `13_20261222_full5-opt23-midfix-batch_ep64_bs1024_L6_F0_32G16W16D16S16C` | **EP64**, L6, **F0**, 16W16D16S16C, `opt23` | `5121114 + our_opt2.patch` | 同 `12`，`F=0` | 1599.0 | 416.8 | 669.5 | 774.5 / 503.0 *(r0:795.3)* | p50/p90=`2.00/10.74`, 死谷 **2处**(33us), `fix_out=187` | `batch_n=2` 导致 `med_6_15` 和 `tail` 变差 |
| 14 | `14_20261222_full5-opt23-opt3-noddr-prefetch_ep64_bs1024_L6_F1_32G16W16D16S16C` | **EP64**, L6, **F1**, 16W16D16S16C, `opt23` | `5121114 + our_opt3.patch` | 修复 64P `W0`/`AIC0` DDR 扫描冻结 + 撤 `batch_n=2` + In-Flight Prefetch + 先原子后读 meta | 1703.5 | 425.8 | **576.6** | 767.5 / 653.7 *(r0:762.8)* | p50/p90=`0.44/4.35`, 死谷 **0**, 半空 **37us**(min=6), `W_bar=3.83us` | `W_end -123us`、`W1` 切换 `40→20.7us`、tile 间隔均匀化至 `0.44us`；残留 90us Shared 4-way 错峰空泡 |
| 15 | `15_20261222_full5-opt23-opt3-noddr-prefetch_ep64_bs1024_L6_F0_32G16W16D16S16C` | **EP64**, L6, **F0**, 16W16D16S16C, `opt23` | `5121114 + our_opt3.patch` | 同 `14`，`F=0` | 1560.9 | 415.3 | **549.1** | **741.5** / 544.3 *(r0:744.7)* | p50/p90=`0.44/3.95`, 死谷 **0**, Wave 切换空泡 **0** | `Wave 0→Wave 1` 切换空泡彻底消失，`G_end -34.9us` |
| 16 | `16_20261222_full5-opt23-opt4-2stagger-leadw1_ep64_bs1024_L6_F1_32G16W16D16S16C` | **EP64**, L6, **F1**, 16W16D16S16C, `opt23` | `5121114 + our_opt4.patch` | `opt3` + `2-way stagger` + `lead_w1_exp` + `idle_diag` | 1701.4 | 407.7 | 593.1 | 779.4 / 649.9 *(r0:781.5)* | 90us Shared **31/31 全满**，但 `317us` 新出 1 死谷，`WaitW1=15.2us` | 证实 `2-way stagger` 彻底消灭 90us 空泡，但 `lead_w1_exp` 破坏 GMM2 缓冲垫属负优化 |
| 17 | `17_20261222_full5-opt23-opt4-2stagger-leadw1_ep64_bs1024_L6_F0_32G16W16D16S16C` | **EP64**, L6, **F0**, 16W16D16S16C, `opt23` | `5121114 + our_opt4.patch` | 同 `16`，`F=0` | 1560.2 | 405.7 | 564.8 | 748.4 / 544.6 *(r0:753.7)* | 死谷 **2处** (`141/230us`), `WaitW1=24.8us` | 同 `16`，确认应回退 `lead_w1_exp` |
| **18** | **`18_20261222_full5-opt23-opt3-2stagger_ep64_bs1024_L6_F1_32G16W16D16S16C`** | **EP64, L6, F1, 16W16D16S16C, `opt23`** | **`codex/megamoe-gmm-opt-swiglu-trace` (`32490cc`)** | **`opt3` + `2-way stagger` + `idle_diag`（回退 `lead_w1_exp`）** | **1693.1** *(bench 1701.4)* | 417.2 | **578.0** | **766.1 / 651.5** *(r0: **751.7**)* | **p50/p90=`0.43/2.72`, `big_ge15=4.2us`, 死谷 `0`, 半空窗 `0`!** | **当前 `F=1` 最优：全程无 `>=10us` 半空窗，`total_wall` 较主干降 `~158us`、较 `08` 降 `135.8us`，`G_end(r0)` 较主干降 `140us`** |
| **19** | **`19_20261222_full5-opt23-opt3-2stagger_ep64_bs1024_L6_F0_32G16W16D16S16C`** | **EP64, L6, F0, 16W16D16S16C, `opt23`** | **`codex/megamoe-gmm-opt-swiglu-trace` (`32490cc`)** | 同 `18`，`F=0` | **1540.4** *(bench 1555.0)* | 413.4 | **548.6** | **742.5 / 544.2** *(r0: **743.7**)* | **p50/p90=`0.44/5.19`, 死谷 `0`** | **当前 `F=0` 最优：`total_wall` 较 `10` 降 `89.8us`，`W_end -120.4us`，`G_end(r0) -37.5us`** |

---

## 三、待合入主干上游进展（`2026-12-22` 快照）

- `origin/codex/megamoe-pooled-dev` 已从 `f8e1494` 更新至 **`d8fe77f`**（合入 Combine Stage 1~4 `0f662ee`，含 6+2 QP 端口切分与全 AIV 协同 Reduce，EP32 Combine 2.01x 加速）。
- 后续若将 `32490cc` rebase 到 `d8fe77f` 并重跑 64P，请从 **`20_...`** 起继续追加登记到本表。
