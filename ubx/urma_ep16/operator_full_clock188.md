# .188 完整算子 BS512 校时测试

绿区执行入口：

```bash
python ubx/urma_ep16/operator_full_clock188.py --args-file ubx/urma_ep16/operator_full_clock188.args.example.json
```

源码固定为 `43f6c399881e47d4593a2e35932a0daf88b1a56f`。在 `bac66bb` 基础上增加56核本地 SyncAll 汇合，完整 ABI 升级为3，worker 和 kernel 必须一起编译。脚本在绿区取得固定源码及 gitlink 依赖，通过 SSH/SCP 上传到服务器后编译，服务器不访问 GitHub。

`operator_full_sites.json` 指定 .188 的 CANN 9.2.T101、RootInfo、BS512 fixture 和固定版本校时源码/安装目录。控制器按 PCI 地址选择八个网卡，每两个 rank 共用一张网卡，不假定接口叫 `hrn5_N`。脚本核对数据 hash、75 个 Kernel/include/Host 源文件 hash、NIC ACTIVE 状态及 NPU/NIC 占用；设备忙或状态未知即停止，不结束其他进程。

使用现有 `ubx_clock_calibrate` 训练 16 份 MTE READY 模型。每轮在同一 stream 上按 `sleep_at → start event → full operator → end event → barrier` 执行。BS512 共 61 轮：10 轮预热、50 轮测量，第 0 和第 60 轮开启详细内部 trace。首轮额外打点用于诊断预热失败，第 10–59 轮保持无详细打点。每核耗时以设备 begin 到进入 SyncAll 的 end 计算；rank 耗时以最早 begin 到最后一个 SyncAll 返回计算。校准、定时等待、独立 barrier、Host 校验及下载均不计入。ACL event 仅作诊断。

结果核对 16 rank 全部轮次、完整输出、Count/bitmap、64 个源端 CQ、56 核状态，以及共同目标和实际入核偏差。末轮原始打点按冻结模型换算到共同目标时间轴，下载后核对 16 份源文件 hash，CQ 改为所属核轨道上的起止箭头，各核显示 core_total 和 local_sync，另显示 rank_total 与独立 DeviceBarrier。输出目录最终只保留 `operator-full-bs512.trace`。模型估计的时钟对齐不代表独立仪器测得的物理同步精度。

脚本保存每个阶段的 `.green.json` 和 `.green.log`；失败退出非零，不能将证据收集成功解释成测试通过。不得重放已有 trial。继续测试时为 `trial` 和 `directory` 同时指定新的值，先检查此前副作用。脚本不重启、不 reset、不终止其他工作负载。

默认 trial4 使用新的证据目录。设备打点统计覆盖800个rank样本、44800个core样本及50个每轮最慢rank样本，分别给出均值、P95；trace 仅取相同轮次的时间戳，核对全部同步到达和返回顺序。

## 用户指定的后续重试规则

使用 `operator188_retry_until_pass.py` 和同名 args 示例。每次先读取16张卡和八个NIC的占用，记录PID、starttime和exe，发送信号前重新核对身份，先TERM，必要时KILL。仅清理本次查询到的用户NPU/NIC占用进程，保留驱动服务及所有测试证据，不重启或reset。清理后资源未知或仍忙时不启动负载。

固定源码与校时、BS512、10轮预热、50轮测量、首末轮详细打点参数。当前批次使用trial5到trial14，最多进行10轮清理和测试；失败直接继续，不调用诊断脚本，不根据错误修改参数。首次完整通过即停止。每轮结果和批次状态独立保存，成功trace仍是目录中唯一文件。批次ID、trial及目标目录已使用时拒绝重放；用`operator188_retry_status.py`只读获取已保存状态。
