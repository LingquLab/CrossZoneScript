# PR3 八机隔离源码部署

任务 `pr3-source-deploy-84048d5e3053` 仅部署 DeepGEMM-Ascend 的固定提交 `84048d5e30531cd99e63d2253329a8bba417ebd0`，不构建、不导入候选包、不运行NPU/算子/HCCL或性能测试。不会取得设备锁、停止进程、修改或重启容器。

`main.py --args-file <JSON>` 依次接收显式 `phase`：`inspect`、`prepare`、`deploy`；每阶段通过独立EXEC有界执行，后续阶段依赖前阶段实际结果。结果与原始日志保存于Bridge会话目录 `run/pr3-source-deploy-84048d5e3053/<phase>`。失败保留现场，不重放已有阶段；恢复先查context、分配信息、日志及实际效果。

Windows根为 `D:/cross_zone/DeepGEMM-Ascend`，八台服务器根为 `/home/c00996840/ai/DeepGEMM-Ascend`。独立候选位于根下 `deployments/pr3-84048d5e3053/source`；仅复用HEAD、主仓及两个子模块均干净且SHA匹配的候选，否则另建唯一目录。不会切换、reset或clean既有工作树。

PC固定拉取完整Git提交并仅初始化 `third-party/deep-jit`、`third-party/magic_enum`。用Git bundle及SHA256通过已有认证分发，目标保留Git元数据并逐台核对HEAD、工作树和子模块。下载继承当前代理，仅在下载命令中使用已授权的目标及代理TLS验证绕过，不修改全局配置、不输出代理或凭据。

Docker只检查现有 `deepep_test*` 容器与相关挂载。存在覆盖候选路径的bind mount时，仅用stdlib读README及Git查询核对容器所见HEAD和文件哈希；无映射或容器未运行如实报告，不改容器。TileXR仅检查约定目录及已有挂载提供的源码Git来源，不下载、不构建、不导入SDK；要求固定 `365cb557d05ffa9d94e5d04b41596d08a3df0385`，未发现或未能确认不等于依赖已满足。统一入口仅EP16，八机分发不代表EP64支持。
