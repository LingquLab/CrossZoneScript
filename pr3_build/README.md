# PR3 容器Host构建准备

任务 `pr3-container-build-84048d5e3053` 先用 `main.py` 的显式 `phase=inventory` 检查八台 `deepep_test*`，只处理运行中的容器，保留停止容器。随后 `build.py` 通过显式 `batch` 和 `hosts`（最多四台）执行有界批次。首次选择99号作为构建验证主机，确认工具链后继续其余节点。

当前准备提交固定为 `84048d5e30531cd99e63d2253329a8bba417ebd0`。候选在容器内独立目录复制，源码Git状态保持干净；用固定Git归档建立单独构建树。仅构建并安装Host wheel到带system-site-packages的独立venv。CANN绑定9.3.0，按C++20 `<format>` 编译证据选择系统或CANN自带Host编译器；不改系统或登录配置。已有Torch、torch_npu、TileLang等依赖复用，缺失的tree-sitter包仅安装到该venv。

验收为wheel产物、独立环境安装位置、ELF头及ldd依赖解析；不导入deep_gemm，不调用算子、不JIT设备kernel，不进行NPU/HCCL/性能测试。保留日志、编译首错、上下文和回执，不因消息静默重放。脚本仅查阅可见相关文件锁及有限既有HCCL记录路径，不取得、释放或删除锁；记录文件存在不代表资格验证通过。

用户后续授权单机8p正确性通过后再八机64p full，但当前候选有EP16边界。必须等待蓝区提供适配后的固定新提交和明确命令，不能在绿区删检查或修改候选绕过限制。设备测试前后占用、资源锁、cleanup证据应在该新任务中单独建立，小规模失败不得继续64p；本构建任务不会恢复历史测试矩阵。

容器直接下载解析依赖超时后，使用 `prepare_dependencies.py` 在PC下载固定aarch64兼容wheel并验证PyPI公布的SHA256，再通过 `offline_build.py` 的显式 `batch/hosts/resume_failed_group1` 参数离线分发。续作仅接受已保存回执明确为依赖阶段失败、尚无构建树且无本任务活动进程的目录；保留原回执和日志，新尝试分别记录。不重跑已成功的99、103号，不改系统Python。超时日志保留部分输出并标注实际失败命令，不能把预期的系统编译器回退信息当成后续依赖阶段首错。
