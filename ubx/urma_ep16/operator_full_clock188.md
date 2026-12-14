# .188 完整算子 BS512 校时测试

绿区执行入口：

```bash
python ubx/urma_ep16/operator_full_clock188.py --args-file ubx/urma_ep16/operator_full_clock188.args.example.json
```

源码固定为 `8c9b4181d8bdd9b55b4a1f338a877ce666346cfa`。算子实现与 `bac66bb` 相同，测试 worker 增加校时和按 rank 传递网卡名称。脚本在绿区取得固定源码及 gitlink 依赖，通过 SSH/SCP 上传到服务器后编译，服务器不访问 GitHub。

`operator_full_sites.json` 指定 .188 的 CANN 9.2.T101、RootInfo、BS512 fixture 和固定版本校时源码/安装目录。控制器按 PCI 地址选择八个网卡，每两个 rank 共用一张网卡，不假定接口叫 `hrn5_N`。脚本核对数据 hash、75 个 Kernel/include/Host 源文件 hash、NIC ACTIVE 状态及 NPU/NIC 占用；设备忙或状态未知即停止，不结束其他进程。

使用现有 `ubx_clock_calibrate` 训练 16 份 MTE READY 模型。每轮在同一 stream 上按 `sleep_at → start event → full operator → end event → barrier` 执行。BS512 共 61 轮：10 轮预热、50 轮测量，第 0 和第 60 轮开启详细内部 trace。首轮额外打点用于诊断预热失败，第 10–59 轮保持无详细打点。校准、定时等待、独立 barrier、Host 校验及下载均不计入算子 ACL 耗时。

结果核对 16 rank 全部轮次、完整输出、Count/bitmap、64 个源端 CQ、56 核状态，以及共同目标和实际入核偏差。末轮原始打点按冻结模型换算到共同目标时间轴，下载后核对 16 份源文件 hash，输出目录最终只保留 `operator-full-bs512.trace`。模型估计的时钟对齐不代表独立仪器测得的物理同步精度。

脚本保存每个阶段的 `.green.json` 和 `.green.log`；失败退出非零，不能将证据收集成功解释成测试通过。不得重放已有 trial。继续测试时为 `trial` 和 `directory` 同时指定新的值，先检查此前副作用。脚本不重启、不 reset、不终止其他工作负载。
