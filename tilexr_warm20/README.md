# 512 B MTE3 排空测试准备

候选代码固定为 TileXR `feat/mem-mte3-warmup20-measure80` 的
`2f00de733b26ce88134074182724b1521a237eac`，不改变正式算子。

## 准备入口

`prepare_green.py` 只读取环境、取得固定源码、在私有目录编译核心 runtime 与
Host/Device 产物、部署并检查文件哈希和动态库，最后生成六组场景的配置、
逐 rank 启动命令预览和禁用执行的 controller。不会运行测试可执行文件、
初始化 communicator、分配设备内存或启动 kernel。

私有部署候选覆盖用户给定的三个 pod。环境读取使用现有授权登录链路，
主机 53 的 SSH 端口是 2222，其他候选端口为 22。探测失败的节点不会当作可用。
同 pod 选择两台不同主机；跨 pod 保持源、目标方向。同机为 8p，其他为 16p。

## 六组场景

| 名称 | 源与目标 | 目标卡 |
| --- | --- | --- |
| `warm20-same_pod1-v1` | pod1 内两机 | 对端 0、4 |
| `warm20-same_pod2-v1` | pod2 内两机 | 对端 0、4 |
| `warm20-pod1_to_pod2-v1` | pod1 → pod2 | 对端 0、4 |
| `warm20-same_pod3-v1` | pod3 内两机 | 对端 0、4 |
| `warm20-single_host_fullmesh-v1` | 同机 FullMesh 域 | 本机 0–7 |
| `warm20-pod1_or_pod2_to_pod3-v1` | pod1 或 pod2 → pod3 | 对端 0、4 |

所有场景固定源卡 0、单个活动 AIV、512 B 源和目标地址对齐，按 peer 串行
启动独立 kernel。每个 kernel 先进行 20 次预热，每次 `MTE3 + PIPE_MTE3`，
随后 `PIPE_ALL`，再开始打点；正式 80 次同样逐次 `MTE3 + PIPE_MTE3`，
最后的 `PIPE_ALL` 在结束打点之前。平均耗时为这段总耗时除以 80。

外层仍是每个目标 5 个预热组、20 个正式组。接收数据、未写区域、源内容和
保护区逐组校验；组内重复写入同一数据，不逐次核验到达。这个指标截止发送端
屏障和排空，不包含接收端逐次 ACK，不是 RTT。

## 恢复执行入口

`run_one_green.py` 的 Git EXEC 参数缺省或 `execute` 不为 `true` 时只展示计划。
用户恢复测试后，才向该入口提供 `execute=true`、`scenario` 与 `choice`。
每次调用只运行一组，使用新的 run ID，不覆盖旧目录。运行前再次检查各节点
产物与连续 60 秒空闲状态；同一部署使用独占锁，批间至少冷却 60 秒。
controller 与 supervisor 有独立运行上限；发现外部占用或未知设备状态即停止，
只清理 run ID、路径、PID 和启动时间均匹配的本任务进程。

每组结束并确认清理后才归档 rank 原始日志、地址、周期打点、数据校验和 CSV。
`validate.py` 按发送 rank 记录的周期频率复算 80 次均值，要求所有 rank 退出和
校验通过，单机覆盖 8 个目标、跨机覆盖 2 个目标，且每个目标有 20 个正式样本。
检查计数是否为 100/20/80，拒绝旧的 100 次计时样本；外部占用记录不能当作性能通过。

CPU 编译、动态库检查和离线验证通过只说明准备完成，不能代替硬件结果。
所有正式结果都保留在绿区，本次准备保持 `execution_authorized=false`。
