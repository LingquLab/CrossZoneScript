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
组 ACK 等待失败时，同时回读源窗口偏移 16/24/32/40/48/56/64/72 的 CKE，
分别观察源传输、本地完成汇合、metadata 本地完成、ready、credit、转发、窗口通知本地完成、
metadata 远端通知进度。
这些值只用于定位当前停点，不把 CKE 位本身当作 payload 正确性或原任务清理通过。

查询前取得本机会话约定的 host/device 锁并核对设备进程占用。完整日志留在部署仓库的
`run/<run_id>/<hostname>` 下，只回传少量控制状态、查询及引用释放结果。
静态 mission 标记或查询结束后短暂残留的进程记录，不单独证明原任务仍在运行或已安全释放。

`payload_readback` 默认关闭。显式传入 `xn_start=128`、`gsa_start=128`、`loop_id=0`
与 `saved_run=ccu-direct-20261203-self-ctp-r9` 时，先核对保存任务的提交、设备和失败结果，
再读取它分配的 119 个 XN、9 个 GSA 和 Loop 0 上下文。GET_GSA=202、GET_LOOP_CTX=209
与 Loop v1 布局来自 hcomm v9.2.0 源码；查询只使用 GET 操作，不启动负载。
完整 token、地址和寄存器数组留在绿区日志，只回传地址非零/对齐、步长、GSA 与发布地址的
一致性及 Loop 控制状态。这些是原进程退出后的静态值，不能认作首次异常发生时的现场。

`payload_readback.main_program` 默认 `false`。显式开启时，`saved_run` 必须指向 r13 的
`ccu-direct-20261203-chunk4k-r13`，改读 mission PC 及前七条指令，不读取前一轮的 Loop
上下文。只回传操作码和其中传输指令的长度、源偏移、channel/完成位等字段；源偏移以
Marker 的源 GSA 和该固定用例的 signalOffset=1904640 推导，属于进程退出后的静态诊断。

`compare_peer_endpoints.py` 复用本会话已保存的 r4 双卡控制器，固定
`B01-CPU2` 的 2/3 卡，候选由完整 `candidate_commit` 和隔离 `source_stem` 指定。
参数必须显式传入 `force_peer_endpoints=true` 和唯一 `run_id`；
它只启用 SDK 已有的 `TILEXR_CCU_DIRECT_FORCE_PEER_ENDPOINTS`，另存本轮目录，保留原用例、
占用检查、锁、超时和原生清理要求。历史未确认的清理状态不因此改写。
该实验检验 Marker 本地完成等待是否局限于 legacy 端点路径；两卡保存 trace 的端点和 CCU
均在 die 0，不能将缺少跨 die 配置直接认作根因。只回传路径、正确性和清理摘要，
完整控制器、传输输出及结果 JSON 保留在绿区会话目录，不重复官方 HCCL 资格验证。
适配器固定已读控制器的 SHA-256，并在执行前独立限定主机，避免依赖其主机条件的具体写法；
控制器摘要变化时停止，先读取实际内容，不放宽设备或验收范围。

`query_self_tp.py` 在保存现场对应的 63 的 2/3 卡 EID（PFE 3、die 0）上，分别查询
self RTP 和 CTP。显式参数中的 EID index 必须匹配现场，查询前复用占用检查和兼容锁。
它只创建临时 RA context，不创建 CQ/QP、不注册 payload、不调用 TP 属性设置，不安装或提交
CCU 指令；查询返回码、异步完成结果、TP 数量与自身引用清理分开记录。
入口的 `success` 仅表示查询及自身引用释放完成，不代表 TP 一定可用，也不代表功能用例通过。

`build_self_transport.py` 固定候选提交，通过 bundle 部署到两机独立 detached worktree，
保留原 Windows 与 Linux PR 工作区。CPU 回归先确认旧实现会在 self CTP 用例中失败，
再要求新候选通过；之后完成 SDK、kernel、用例构建及动态库依赖检查。
`run_device_validation` 默认关闭；显式开启时，仅在两机构建和 CPU 回归均通过后，
调用双卡控制器在 63 上执行完整功能验证。任何失败均保留日志和失败状态，不重复 HCCL。

构建汇总异常时，`resume_self_transport.py` 只读重查两机保存结果、当前源码身份、CPU 回归及
产物哈希，同时保存传输主机标记和本会话 SSH alias 解析。两机结果均得到独立确认后，
才按显式 `run_device_validation` 开关继续尚未启动的功能验证；不会重跑构建或改写原失败结果。
目录标签与当前主机名不一致时，必须先保存实际连接地址、两机目录和结果摘要，再显式传入
`source_node` 选择已有源码目录。恢复检查要求实际 SSH 服务端地址与会话 alias 解析一致，
逐机验证当前 commit、CPU 回归和产物哈希；回传实际主机名与原保存主机名，不把目录标签当作主机身份。

`compare_peer_endpoints.py` 的 `backup_and_remove_rootinfo` 默认关闭。显式开启后，在占用和
锁检查通过后，备份用例实际读取的 rootinfo，并把原目录项原子移到同目录的任务专属名称；
本轮退出时恢复并核对内容、symlink、owner、mode 和 mtime。备份与恢复状态保留在本轮
`rootinfo-backup` 目录，原文件名若被重新创建则保留两份文件并报告恢复失败，不覆盖未知改动。
此实验保持 peer 路径与用例不变；文件缺失导致准备阶段退出时，保留功能失败结果。

`capture_failure_operands` 默认关闭，不能与 rootinfo 移除实验同时开启。显式开启时，
在本轮 `observer-build` 目录编译 aa1 候选原用例的独立诊断副本：成功创建 mission 后注册
`rtRegTaskFailCallbackByModule`，Wait 失败后、原 Close 前借用该 context 的 session 读取
XN、GSA、CKE、mission、Loop 及其指令，并重新查询有效源地址的 process token。
回调只记录 runtime 给出的异常字段；`submittedInstruction` 是提交入口，不称为失败 PC。
快照分别记录地址是否落在本轮 pool、token 是否对应查询和安装 plan，查询失败保留原返回码。
不修改候选源码、原二进制、SDK 或 kernel，不改变输入、验收与原生清理；诊断异常也不覆盖
原 Wait 返回码。编译失败时不启动负载，完整构建和诊断日志留在本轮目录。

`source_execution` 默认 `native_loop`。显式指定 `main` 时，必须同时开启诊断副本：
只在本轮目录复制并编译候选的 routed pipeline，把 HBM 源端 Loop 包装替换为相同
`SourceBody` 的顺序调用；payload、metadata、ready/credit、AIV kernel 和完整验收保留。
独立二进制导出该生成入口，mission 准备后确认实际调用了对照生成器，未选中则在 Arm 前停止。
生成器及结果汇总都要求生成程序的 native Loop/LoopGroup 数为零。
这是区分 native Loop 调度与主指令流执行的诊断对照，其通过不能记为原候选通过，也不用于
性能比较。失败时保留 runtime 回调和原生清理；不把前一轮未使用的 Loop 上下文当作当前现场。

`source_transfer_chunk_bytes` 默认 `0`，不拆分请求。仅在 `source_execution=main` 的诊断
对照中可显式设为 `4096`：仍传输完整的 28672 B payload，每包分成七段，每段等待 CCU
完成后才推进源和目标 GSA，最后恢复原每包完成位，继续原来的 metadata、ACK 和验收。
只复用当前 HBM 布局未使用的 XN41/42；不更改 token、注册范围、设备级配置或 rootinfo。
结果必须同时标记分段与主指令流已实际选中；其通过不能记为原候选通过。
