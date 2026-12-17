# pod3 逐次下发与等待诊断的 CPU 准备

固定 TileXR feat/mem-mte3s-warmup20-measure80 的 8904612f。
prepare_green.py 只更新运行容器清单、取得固定源码、编译 runtime/Host/kernel、
读取 ELF 入口、部署文件并校验哈希、SDK 和动态库。导出器与说明也随产物部署。
不运行测试二进制，不初始化 communicator，不分配设备内存，不启动 kernel。

覆盖 pod3 候选，至少两台兼容节点预检通过后生成 16p 三种模式配置：
PIPE_MTE3、MTE3_S、不等待。每种模式源卡 0→对端卡 0/4，100 次、20/80 分界，
逐次三点和六个段边界，101 个 SDK lane。配置 execution_authorized=false。
原始候选源码、编译日志、文件与二进制哈希、部署节点、启动预览和私有部署路径留存。
编译器支持时保存反汇编供检查，不将保存成功解释为没有 spill。

run_one_green.py 和 run_suite_green.py 必须显式 execute=true 才会申请 NPU。
预先生成的 controller 默认禁止运行；真正开始时再启用并重新校验产物、端口、
镜像和连续空闲 5 秒。三种模式固定同一对节点，串行执行，结束先清理再归档导出。
validate.py 复用随源码固定的导出器严格校验 16 rank、两目标、100 次周期和 payload。
所有原始日志与 CSV/Perfetto 仅留绿区，消息只输出紧凑汇总。

本次仅授权 CPU 准备；准备完成不是硬件测试 PASS，后续需要用户恢复运行。
