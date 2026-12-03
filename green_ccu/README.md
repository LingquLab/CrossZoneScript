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
