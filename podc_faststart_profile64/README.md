# 最新快启动分支 64P 对比和原生打点

候选：`codex/pr43-urma-fast-start`，提交 `a627e7331d5cf09647e365e4d1a4b03d8446cc44`。
默认基准：`codex/pr43-urma-m128`，提交 `409f609c672d16b368ea97001daa91b7e8c94012`。
BS256/512/1024，EP384、topk6、H5120/I2304、shared1、balanced、clamp10，RMSNorm 关闭。

对比使用 timer 关闭的结果；快启动原生 timer v11 另跑，用于分段统计和
最终轮次的 CSV/JSON trace。保留快启动路由就绪、metadata release、首包
复合区间、Dispatch WQE、GMM、SwiGLU 和 Combine 等实际已有打点。
没有独立结束标记的纯打包时间不能从复合区间直接推算。

候选 Dispatch URMA、Combine URMA v0；默认 m128 基准 Dispatch MTE、
Combine URMA v0。结果对比的是整个分支和后端配置，不是单独的打包改动。

`prepare_run.py` 仅离线准备：固定源码、复用现有容器和工具链、复用基准
源码与 Host 扩展，补齐 BS512 缓存，构建候选 Host/device，核验原生缓存键，
部署并验证八台。基准 8 个变体，候选 11 个变体（含 timer-on 和 MTE reference）。
此阶段不初始化 NPU、不等待或预留设备；原目录空间不足时停止，不删除文件。

取得离线通过结果后，才部署运行入口、预启动 64 个 CPU worker，并执行
资源等待。每 10 秒复核、最多 30 分钟；八台锁和占用检查均通过后统一放行。
正式运行禁止实际 JIT。所有源码、产物和运行日志与历史任务分开保存。

运行入口 `run_bs256.py`、`run_bs512.py`、`run_bs1024.py` 分组执行；每组依次
测试 faststart timer-off、m128 timer-off、faststart timer-on。每组资源等待
共用 1800 秒预算，64 个 CPU worker 就绪后才开始计入等待时间。已完成组
不重跑，失败组须先检查保存状态；任何 kernel 故障都会停止后续 case。
打点组必须包含 64 份最终轮次 trace、timer protocol v11，以及实际观测到
的非零 fast packet，才算取得已开启 fast-start 的原生打点。

`check_runtime_cpu.py` 覆盖三 case 顺序、完成后不重放、kernel 故障停止、
trace 及 fast packet 检查、进程清理和原生统计汇总。

`collect_profiles.py` 在测试组结束后只读汇集现有文件，直接流传至绿区 PC，
不在远端写入归档副本。逐文件 SHA256、rank ZIP 的 CRC、timer v11、
64-rank 最终轮次共同 reference cycle 和 kernel span 均须通过校验。
完整结果包含 192 份 rank profile（各含 CSV/JSON）、192 份 rank 记录、
3 份合并时间线和汇总 CSV。中途停止时只收集已经通过的 profile case，
不会把部分归档成功表述为完整 benchmark 通过。
