# data-as-flag 64P 预启动复测

远端分支 `codex/urma-dispatch-data-as-flag-ep16` 最新提交已核对，仍为
`685c8ac49ad4eb8aad2fd7a995e5b18180578d95`。先复测此前失败的 BS256。

复用已有 dataflag/faststart 产物，八台重新核验源码、扩展、全部设备缓存
和编译禁用包装。原 dataflag worker 的 `main()` 不变，只在其调用前加入
已通过 m128 64P 测试的 CPU 就绪等待点。64 个 worker 就绪时不得初始化
NPU；之后每 10 秒检查资源，最多等待 30 分钟，八台锁及占用复核通过后
统一放行。控制器在运行期间保留 SSH stdin，远端退出后再收集输出。

Dispatch URMA、Combine URMA v0，EP384、topk6、H5120/I2304、shared1、
balanced routing；3 轮正确性、50 次预热、50 次 Event 计时和时钟对齐
均沿用原测试。独立 MTE reference 保留。

不修改业务源码，不重新安装环境，不运行实际 JIT。新日志目录独立于
此前失败记录。kernel 故障保留记录并停止，不自动继续其他 case。
BS256 通过后再执行其余 batch size 与 faststart 基准，才能给出本轮对比。
两个分支的块形状分别为 M256/N256 和 M128/N512，结果是整个分支的对比。

CPU 检查：`python3 -B podc_dataflag_prestart/check_cpu.py`。
