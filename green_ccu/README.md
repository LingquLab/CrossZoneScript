# CCU 握手状态查询

`query_registers.py` 通过会话已有的 tssh 入口，在指定主机上编译并执行一次有界查询。
它仅查询本轮 mission、源 CKE 窗口以及该 mission 当前指令的操作码和等待条件。
查询会创建并释放自己的 ACL、RA、TLV 引用，不安装指令、不启动 payload，
不清零寄存器、不调用 task-kill 或设备级复位，也不清理原测试留下的资源。
`aclrtResetDevice` 仅用于释放查询进程自己的 ACL device 引用。

Bridge 以 `--args-file` 传入显式 JSON 参数：`target_host_name`、带 `{host}` 的
`source_template`、完整 `source_commit`、唯一 `run_id`、`devices`、`mission_id`、
`cke_start`。当前支持已核对的双卡诊断配置 `[2,3]`、mission `6`。
`cke_start` 必须来自实际安装资源，不是上层 `ckeStartId` 配置起点：两卡配置会先分配
local-wait CKE，再分配 source CKE。本轮实际 source CKE 起点为 `334`，marker 等待 `342`。
设备与运行目录没有隐式回退；运行目录已存在时停止，不能以新调用掩盖未知的上次执行效果。

查询前取得本机会话约定的 host/device 锁并核对设备进程占用。完整日志留在部署仓库的
`run/<run_id>/<hostname>` 下，只回传少量控制状态、查询及引用释放结果。
静态 mission 标记或查询结束后短暂残留的进程记录，不单独证明原任务仍在运行或已安全释放。

`compare_peer_endpoints.py` 复用本会话已保存的 r4 双卡控制器，固定 `5ff74887` 候选和
`B01-CPU2` 的 2/3 卡。参数必须显式传入 `force_peer_endpoints=true` 和唯一 `run_id`；
它只启用 SDK 已有的 `TILEXR_CCU_DIRECT_FORCE_PEER_ENDPOINTS`，另存本轮目录，保留原用例、
占用检查、锁、超时和原生清理要求。历史未确认的清理状态不因此改写。
该实验检验 Marker 本地完成等待是否局限于 legacy 端点路径；两卡保存 trace 的端点和 CCU
均在 die 0，不能将缺少跨 die 配置直接认作根因。只回传路径、正确性和清理摘要，
完整控制器、传输输出及结果 JSON 保留在绿区会话目录，不重复官方 HCCL 资格验证。
适配器固定已读控制器的 SHA-256，并在执行前独立限定主机，避免依赖其主机条件的具体写法；
控制器摘要变化时停止，先读取实际内容，不放宽设备或验收范围。
