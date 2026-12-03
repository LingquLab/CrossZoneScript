# TileXR 强制 CLOS 的绿区验证

`entry.py --args-file <JSON>` 接收 Bridge 显式参数，使用现有绿区 TileXR 的
`tools/tssh/tssh.cmd`。本会话只面向授权的 188 主机；私钥仅用于 SSH，源码和
完整日志留在绿区。`inspect` 只读采集指定卡进程及 CANN 接口信息。

后续构建固定 TileXR commit，并使用独立目录保存源码、二进制、哈希和日志。
功能测试采用现有 memory AllGather demo；点对点性能须独立测量，不能用
AllGather 时间冒充发送带宽。无法确认卡空闲时不启动该卡，不能清理他人进程。

`complete` 的显式配置 `compile_only` 默认 `false`，设为 `true` 时只编译且不启动
NPU 工作负载。`wait_timeout_seconds` 默认 `120`，仅等待 busy 状态；unknown 状态
立即停止。P2P 使用独立 AICore binary；计时包含 sender 的 Host launch 与 stream
完成，接收端逐样本验证全部 payload 和 guard，不能据此证明每次内部重复均独立正确。
