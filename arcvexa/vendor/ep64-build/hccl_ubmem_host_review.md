# DeepEP-Ascend UB_MEM Host 初始化兼容补丁草案

状态：草案，未应用、未编译、未进行补丁实机验证。

## 已确认的问题

固定后端版本 `f5ea3045ba7f5c181b10f804f1eabd572db7b431` 在创建 scale-up 内存映射时，对 `COMM_PROTOCOL_UB_MEM` 端点调用 `HcommEndpointGetListenPort()`。当前选定 CANN 9.2.0（HCOMM 时间戳 `20261015_201912253`）对此调用返回 `5 / not support feature`。

这已由原 EP64 运行的 64 个 rank 结果、同 PID 的 HCOMM 日志、180 设备 0 的单卡接口探针共同确认。单卡探针端点创建、销毁、`aclFinalize()` 均成功，只有端口查询返回 5。

现有 9.1.T560 库缺少 `HcommEndpointGetDescNum`、`HcommEndpointGetDescs` 两个符号，不能直接替换运行环境。

## 可行路径的证据

公开 HCCL 接口负责建立并提供 UB_MEM 通道需要的 socket。使用真实 RankGraph 链路描述后，180 的 0、1 卡已验证：

- `HcclCommInitRootInfo`、`HcclCommMemReg`、`HcclChannelAcquire` 成功。
- 两边均通过 `HcclChannelGetRemoteMems` 找到标签、大小匹配且地址非空的唯一对端注册。
- AIV 通道由专用通信域持有，随 `HcclCommDestroy` 释放；随后显式释放设备内存并 `aclFinalize`，返回值全部为 0。
- 进程退出码均为 0，测试前后两卡均确认空闲。

对应绿区探针目录：`/home/c00996840/ai/ArcVexa/.arcvexa/probes/hccl-ubmem-20261204_195047`。

这验证了双卡的通道建连、映射和释放，未运行 dispatch/combine 内核，不能当作 EP64 正确性或性能结果。

## 草案的具体变化

补丁文件为 `hccl_ubmem_host.patch`，清单和内容 SHA256 见同名 JSON。上游预期变更仅有：

1. `csrc/kernels/comm/hcomm.hpp`：移除 UB_MEM 端点的监听端口查询及手工通道建连，接入专用 HCCL 映射上下文；销毁映射上下文后再释放原工作区。
2. `csrc/kernels/comm/hccl_ubmem_context.hpp`：新增 Host 辅助类，创建专用 HCCL 通信域、注册原工作区、从 RankGraph 取得实际 UB_MEM 链路、批量建连并按标签和大小匹配对端指针。

成员列表在初始化时按网络层缓存，避免为每个对端重复查询同一层的成员信息。所有新增操作都发生在 buffer 初始化或销毁阶段。

设备内核、dispatch/combine 算法、`DeviceContext` 布局、路由、输入参数和计时区间均保持原实现。原始 CTP/RTP Jetty 建连及通道等待方法由生成器逐字核对。

专用通信域使用 RAII，在构造失败时也尝试释放已经取得的通信域。正常路径显式检查通信域销毁返回值。AIV 通道不调用仅支持 CCU 的独立通道销毁入口。

## 已完成的草案检查

- 固定源 revision 和原始 `hcomm.hpp` 的 SHA256。
- Python 生成器语法检查。
- 对实际固定版本 checkout 执行 `git apply --unidiff-zero --check` 成功。
- 核对补丁只变更上述两个文件；原 checkout 仍保持干净。

为避免补丁文件内部的空白上下文行，草案使用零上下文 unified diff；实际应用时必须先检查清单中的原文件 SHA256，并使用 `--unidiff-zero`。不接受版本漂移后盲目套用。

## 授权边界与后续验证

项目 `AGENTS.md` 第 72 行规定：“外部后端默认使用 `third_party/` 下的 Git 子模块；版本变更提交主仓 gitlink，不修改上游算子逻辑。”本草案涉及上游 Host 实现，实际应用前需要用户明确授权本次例外。

授权后只在隔离构建副本中应用补丁，保留固定版本 checkout、原 wheel 和原后端安装目录。兼容版本使用独立产物及安装目录，记录基线 revision、补丁 SHA256、wheel SHA256；不会伪造固定版本的构建身份。

后续依次完成原生构建与导入、小规模 buffer 生命周期及 identity 验证、原始 EP64 用例验证。原始目标仍是总 token 256、每 rank 4 token、EP64、H=5120、384 专家、topk=6、BF16、balanced/distinct_ranks、预热 1 次和正式采样 3 次。

成功必须包含全部 64 rank 的正确性、正式采样及清理结果。缺少理论基线时不产生百分制分数。若失败，保留证据并先只读取证。
