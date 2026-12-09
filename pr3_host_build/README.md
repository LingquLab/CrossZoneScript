# PR3 宿主构建准备

依据2026-12-09最新绿区规则，后续默认在八台宿主机构建和测试。旧容器源码、wheel、独立venv及失败日志保留，不再自动续作容器构建；只有用户重新明确要求容器时才改变位置。

`inventory.py --args-file <JSON>` 当前接收空对象，逐台检查实际宿主Python、CANN、工具链和包元数据；复用的静态元数据脚本虽位于 `pr3_build`，实际由宿主解释器执行，不进入容器、不导入候选包。每卡执行一次有界进程占用只读查询，并收集可见文件锁及限定路径内的既有HCCL记录位置；不取得或释放锁、不运行HCCL。未找到记录或文件锁不等于已取得资格或独占资源。

源码与宿主日志位于 `/home/c00996840/ai/DeepGEMM-Ascend` 下的独立任务目录。后续复用实际宿主依赖，缺失项补入项目隔离环境，不复制容器二进制或包路径。下载失败可在单个下载命令中使用 `http://141.1.209.5:9999`，保留原版本与hash核验，不写全局代理。

等待蓝区提供适配8p/64p后的新固定提交和明确命令。当前仅环境与构建准备，不因编译成功或资源空闲自动开始设备测试。未来仅本组单机8p正确性通过后才允许八机64p full，并需分别建立前后占用、资源锁、cleanup证据；不恢复历史矩阵。

宿主环境版本不统一，计划使用系统Python3.11建立项目独立venv，并固定CPU Torch2.10.0、torch-npu2.10.0.post7及含Ascend命名空间的TileLang0.1.16。143号已有完整开发头文件，先在其宿主准备依赖缓存。直接下载其余包出现PyPI文件读取超时后，`prepare_pc_cache.py` 只复用已完成的CPU Torch wheel，改在绿区PC跨平台下载其余wheel，并按Linux/aarch64/Python3.11的metadata marker检查依赖闭包；不得将Windows解析结果直接当作Linux依赖齐备。

`export_headers_host.py` 只读打包143号已安装RPM开发包的 `/usr/include` 头文件，记录包版本和逐文件SHA256，后续仅解包到项目私有sysroot；不执行RPM安装、不修改系统头文件或现有环境，不混用容器二进制。Windows依赖缓存也保存在 `D:/cross_zone/DeepGEMM-Ascend/deployments` 的独占目录。失败回执与已有下载保留，恢复先检查实际效果。

`build.py --args-file <JSON>` 通过显式 `batch`、`hosts` 分批构建，首批仅143号。每台上传后重新核对全部artifact的SHA256，在独占目录建立无system-site-packages的Python3.11 venv，从固定pip wheel离线引导安装，再以带hash的requirements.lock离线安装完整依赖并执行pip check。从固定源码及两个子模块的Git归档创建独立构建树，使用现有CANN9.3 Host编译器构建wheel；通过pip check、ELF头和ldd核验，不导入deep_gemm、不JIT设备kernel。超时只收尾本命令创建的CPU辅助进程组，不触碰外部占用或申请设备锁。项目env.sh仅供显式加载，不修改系统或登录配置；编译通过不代表TileXR SDK、HCCL资格或8p/64p运行已通过。

143号首次Host构建在导入Torch-NPU前因未设置ASCEND_OPP_PATH失败。后续构建在一次性shell中加载指定CANN9.3的vendor set_env.sh，只采集白名单路径变量，验证OPP目录存在；不关闭Torch后端检查来绕过错误。可选JSON字段 `resume_canary` 默认false，显式true仅接受该已确认环境失败的143号canary：先验证所有权、原回执、依赖锁、Git归档及没有活动任务辅助进程，再复用已安装依赖，从编译阶段续作。原回执和日志保留，新尝试独立保存。

canary在完整CANN环境下已编译并安装Host wheel，后续pip check显示vendor Python包依赖缺失。`inspect_cann_requirements.py` 只读收集实际metadata约束；`extend_cache.py` 复用原下载，建立包含CANN依赖的新缓存，原缓存不变。`finish_canary.py` 只向原143号任务目录补传新增wheel，向私有venv离线安装，然后在完整CANN激活环境下做pip check和已有扩展的ldd/readelf检查，不重编wheel。后续新宿主批次显式传 `cann_dependencies=true` 才使用扩展缓存，默认false。包安装忽略系统pip目标配置，确保目标为任务venv，不改共享系统。
