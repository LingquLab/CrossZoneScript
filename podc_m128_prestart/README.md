# m128 64P：预启动 CPU worker

固定业务提交 `409f609c672d16b368ea97001daa91b7e8c94012`，Pod C 八台，BS256。
复用现有容器、工具链和离线缓存；不修改业务源码，不允许运行时编译。

`execute.py` 先部署独立的测试入口并核验八台产物。`build.py` 保留原 worker
的 `main()` 函数，只在调用它之前加入 `gate.wait()`。原 launch 的运行超时
从放行后计算，CPU 等待另有上限。原测试目录和历史日志不改动。

八台先启动 torchrun 和 64 个 worker，完成 Python 导入；每个 worker 确认
`torch.npu.is_initialized()` 为 false，写入 CPU 就绪记录，在 `set_device`
之前等待。八台全部 `CPU_READY` 后才开始资源等待：每 10 秒检查，最多
1800 秒。取得八台原有资源锁、检查协调器预留并复核全部设备空闲后，
统一发送 RUN。随后执行原 HCCL 初始化、case 创建、3 轮正确性、50 次预热
和 50 次 Event 计时；原占用保护与严格的 64-rank 汇总保留。

部分取锁失败时释放本轮取得的锁，保留 CPU worker 等待下一次尝试。
超时、连接断开、异常或中止时，使用本任务的 abort 标记停止自己的进程组。
不停止未知进程，不绕过协调器或占用检查。一个启动回执只允许执行一次；
传输异常时先读取状态，不能直接重发。

就绪和放行时间分别保存为 `rankNNNN-cpu-ready.json` 和
`rankNNNN-released.json`。`prestart-state.json` 保存汇总状态；详细 rank、
worker 和占用记录保存在本轮 results 目录。

蓝区检查：`python3 -B podc_m128_prestart/check_cpu.py`。
这些检查覆盖启动顺序、放行条件、部分取锁释放、等待超时清理、原计算
函数一致性和原 64-rank 汇总；实际 NPU 行为以绿区测试结果为准。

首轮预启动已确认 64 个 worker 在未初始化 NPU 时就绪，但控制器的
`communicate()` 提前关闭 stdin，使远端将正常运行误判为断连。修正后先
`wait()` 等远端退出，再读取 stdout/stderr；真实子进程回归覆盖这个 EOF
问题。`execute_retry.py` 在新的 `-v2` 目录执行，保留首轮回执和日志，并
要求首轮状态已结束且八台清理确认通过。
