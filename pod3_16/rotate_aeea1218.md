# EP16 push-only AEEA

比较 A 密集 slot-major 与 E 稀疏 token-major、按 token 轮转 slot。继续使用已经准备好的 `433b607cfbc9563b37839cf27f98e1d993003941` 稀疏 push-only 快照、Host 扩展和工作目录；不修改产品 kernel。已在 pod3 的 58/59 完成一批性能用例，A/E P50 为 56.172/55.948μs，结果及恢复范围见下文。

| 模式 | metadata 低 24 位目标行 |
| --- | --- |
| A | `slot * 256 + token` |
| E | `2 * (token * 6 + (slot + token) % 6)` |

E 保留每个 token 的六个偶数物理行，只循环改变逻辑 slot 与物理 slot 的对应关系。Shared 仍从行 3072 开始。两个 bank、workspace、源 payload、源地址、目标 rank、发送顺序及每条 10240B 搬运量在 A/E 之间固定。测试仅关闭接收规约、探测和 restore，不能用本配方验证完整 Combine。

## 启动

在既有绿区 Windows 工作目录中运行，使用同一 CrossZoneScript 分支的完整目录：

```text
python pod3_16/rotate_aeea1218.py
```

默认阶段为 `perf`；也可通过 `--args-file` 指定包含 `{"phase":"perf"}` 或 `{"phase":"status"}` 的 JSON 文件。`status` 只读取已有状态。

需要保留前一次稀疏实验的构建材料：

- 绿区 `D:/1-code/261209_mega/profiling/1217_pod3_sparse_abba_ep16/build-complete.json`。
- 跳板机 `/home/cyj/combine32-compare/pod3sparse1217/ep16/recipe/host-build-complete.json`。
- 58/59 上的 `/home/cyj/combine32-compare/pushonly1217-sparse433b607` 和 `/home/cyj/combine32-compare/pod3sparse1217-ep16-work`。

不需要重新构建 Host 扩展或更改产品源码。每个 rank 首轮检查原生 `kernel.o` 的 SHA256 为 `f02ed3d4ea0609c29f09d462cf97567a9fc4aefb7f0d645e49d01e3083c4d203`，并检查整个运行中二进制、workspace 指针及源 payload 哈希不变。

## 调度与校验

沿用节点 58/59、EP16、BS256、H5120、I2304、E384、TopK6、Shared1、BF16、LL1、MTE、balanced、每专家 64 行和 `global_rank * 1024B` 窗口偏移。空闲检查与 `/tmp/megamoe-eight-npu.lock` 继续覆盖实际测试。

每个 block 的模式为 A/E/E/A，bank 为 0/1/0/1。10 个预热 block 后执行 30 个正式 block，A/E 各 60 个正式样本，每种模式在每个 bank 上各 30 个。每轮均在计时外初始化同一范围的全部 3072 个 Routed 物理行和 Shared 后缀，并校准、对齐 rank 启动。

首个预热 block 对全部 rank 回读：按目标行公式将物理行还原为逻辑 `[slot, token, hidden]`，检查 payload 位一致、没有 NaN、reduce 输出未写入；E 额外检查奇数行空洞仍为 NaN。正式计时不回读。配对差值为同 block 中两次 E 均值减两次 A 均值，输出 `e_us`、`e_minus_a_us`、`blocks_e_slower`，不沿用 B 标签。

结果写入新目录，不覆盖已有 ABBA：

- 绿区：`D:/1-code/261209_mega/profiling/1218_pod3_rotate_aeea_ep16`。
- 远端配方：`/home/cyj/combine32-compare/pod3rotate1218/ep16/recipe`。
- 远端 case：`sentinel-16p-bs256-pod3rotate1218-tokenmajor-perf-mte`，端口 63851、domain 2851。

`perf-summary.json` 保存 A/E 性能分布、按 bank 及逐 rank 统计、30 个配对差值、二进制身份与回读校验范围；原始 rank 数据位于 `raw/perf-exportNN`。本脚本不自动采集 profiling，也不把先前 B 的跨批结果当作本次 B/E 对照。

## 本地 CPU 验证

```text
python pod3_16/test_rotate_aeea1218.py -v
```

验证轮转映射无重叠且不跨 token、Shared/空洞边界、固定发送 rank 到接收 rank 的低 16 位取值数 A=12/E=8、AEEA 调度及配对统计、错误记录拒绝、AEEA 和原 ABBA 的结果导出。CPU 验证不启动 SSH 或 NPU。

## 已完成的性能与保存结果恢复

实际性能来自 `pod3-rotate-aeea-perf1218` iteration 2，测量实现仍为 `8cfbf4d5`。两台测试持有主机级 8 卡锁，64 次 rank payload 与 32 次 E 空洞检查通过，16 个 rank 各保存 160 轮。A/E 的 P50 为 56.172/55.948μs，P95 为 58.430/58.202μs；30 个块中 E 有 15 个更慢，配对 E−A 中位数为 +0.003251μs、均值为 −0.077233μs。本批没有观察到 E 持续更慢；不是独立进程重复或统计等效证明。

原 Bridge 任务在用户切换目标时取消，随后核对发现两个节点均已 PASS，但控制器退出 1、完成标记缺失。`rotate_aeea_status1218.py` 只读检查后，使用 `rotate_aeea_recover1218.py` 重新校验已保存的全部记录、配方、二进制和偏移证明，补写恢复标记并导出；恢复任务没有启动或重跑 NPU 用例，原控制器失败状态保留。恢复仅适用于脚本中固定并经检查的这批结果，不作为新测试入口。

产品仓库报告为 [combine-pushonly-rotate-aeea-2026-12-18.md](https://github.com/LingquLab/DeepGEMM-Ascend/blob/codex/megamoe-combine-sentinel-nosync-token-major/docs/megamoe/combine-pushonly-rotate-aeea-2026-12-18.md)，版本化结果为同目录 `results/2026-12-18-pod3-pushonly-rotate-aeea.json`。完整 rank 记录仍在绿区 `raw/perf-export01`，本次未采集 profiling。
