# 用户全局测试约束

## MegaMoE 性能测试

以下要求来自用户在2026-12-04的明确指示，适用于后续所有 MegaMoE 性能测试。用户的新指示优先于本文件。

- 参考脚本：`/users/linzhen/codex/references/megamoe/test_mega_moe_perf.py`；用户原始路径为 `C:\megamoe\megamoe性能优化数据\test\test_mega_moe_perf.py`。
- 本次用户明确指定的流程覆盖参考脚本中的旧默认值：AllReduce → 一次 `torch.npu.synchronize()` → 对形状 `[20000, 30000]` 的张量执行20次 `torch.exp` → 连续提交30次 MegaMoE，丢弃前5次，仅统计后25次。不要改成参考脚本原有的20次矩阵乘法、100次调用或后50次。
- 初始化、输入和权重准备、对称缓冲区建立、JIT编译和内核加载在上述连续提交窗口前完成。所有对比版本采用相同的准备与采集流程。
- 在20次exp与30次MegaMoE的连续提交窗口中，不允许增加任何显式或隐式主机/设备同步：不得调用额外的 `torch.npu.synchronize()`、stream/event synchronize、阻塞event等待、collective wait、barrier、`.cpu()`、`.numpy()`、NPU tensor `.item()`、NPU tensor打印、正确性断言读回、L2 flush或每次调用后的host等待。不要使用逐次Event计时。30次调用之间不插入辅助算子。
- 不在连续提交窗口内创建或清零额外测量buffer，不启用逐次校验；性能阶段保留必要buffer的生命周期，复用输入和输出，避免析构引发同步。profiler只在最后一次调用提交之后停止/导出，不在窗口中step或导出。
- 使用profiler的原始kernel/task记录生成 `kernel_details`。按时间排序，验证确有30次目标调用，对每个内核名和Task Type分别取后25次；分开的内核或重叠任务不得相加冒充完整算子时延。
- 报告每卡及跨卡的mean、median、min、max、P95、标准差、变异系数，并检查逐次波动及快慢卡。区分kernel/task耗时、等待时间、端到端耗时和AIV_METADATA；没有对应证据时不得混用。
- 测试版本、包/头文件身份、输入规格、padding张量dtype、同步点、采集方式和样本数必须记录。该流程用于减少测试启动和提交间隙差异，不保证耗时一定接近；如实报告实测波动。
- 当前会话的EP64测试另有持续授权：每60秒检查指定64卡占用，全部空闲才运行；硬件健康告警记录但不作为启动门槛。不得停止其他负载或重置设备。
