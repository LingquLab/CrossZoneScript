# 机器上的通信测试交接

本说明用于交接320项通信测试。源码、两套测试产物和机器端入口均已部署到八节点。当前调度按5分钟以内的批次执行，每批释放资源后至少让出1分钟；具体规则见 `BATCH_EXECUTION.md`。已经有实测历史，当前部署和进度以 `DEPLOYMENT.json`、`./status.sh` 为准。`HANDOFF_ACCEPTANCE.json` 保留初始部署验收，不能代替当前实测结果。

主节点为 `inventory.json` 中node0，本次是 `141.61.94.99`。其他七台为 `141.61.94.103/107/111/139/143/147/151`，每台8卡。使用已有授权账号登录主节点后：

```bash
cd /opt/tilexr-comm-nightly-86d5
./status.sh                 # 只查进度，不启动测试
./check.sh                  # 八节点文件、依赖、RootInfo、320项清单检查，不占NPU
./run.sh                    # 明确允许占用后启动，脱离SSH终端持续运行
./stop.sh                   # 请求当前用例收尾并清理本任务进程后停止
./run.sh --resume-run-id <旧run_id>
```

默认不会自动开始。`run.sh`返回 `START_REQUESTED` 只表示已启动控制进程，实际进度要查 `status.sh`。`run.sh --foreground` 用于保持在线的终端调试。只有run命令会执行NPU用例。

## 已交付内容

- `controller/`：集群控制、校验、状态、超时、重试和续跑的全部Python脚本，只使用标准库及系统SSH。
- `suites/589a3af5ca92/`：Dispatch固定源码、第三方头文件、SDK安装、Host程序、设备ELF与env.sh。
- `suites/a54e016c952a/`：burst-ready对应源码及独立产物。
- `inventory.json`：非敏感的八节点用户、地址和端口；不包含密码。
- `ssh/known_hosts`：从已核对的连接记录复制的任务内host key，不放宽验证。
- `cluster.json`、`DEPLOYMENT.json`：运行配置、基线提交、实际源码与产物散列、部署标识。
- `controller/nightly_cases.json`：完整320项配置。各节点都有源码和产物，集群操作统一从主节点发起。
- `state/`：逐例JSON/CSV、尝试记录、检查点和停止标记；`logs/`为控制进程日志。
- `AI_GUIDE.md`：故障定位、修改、重建、同步与验证方式。

主节点使用其原有SSH key，不搬运私钥。本次只为node5（`.143`）补充了该现有公钥授权；其他节点复用已有认证。机器端执行不需要Windows、HAPI、此聊天记录、密码文档、联网拉代码或pip安装。机器已有的Python、SSH、CMake、g++、CANN 9.3.0和驱动仍是运行/重建基础，均未被安装、升级或修改。已批准的两个SDK符号加载兼容改动仅位于本测试目录的SDK副本，详见 `SDK_COMPATIBILITY.md` 和对应备份，不涉及系统libra或正式仓库。

## 用例与完成标准

Dispatch共312项，为WRITE、分核、pause=0、不使用data-as-flag。数据方向统一为token来源卡→目标expert卡。BS取32/64/128/256/512/1024六档，每卡6个expert，跳过self。每个用例5轮热身＋5轮测量。

三种行规格为5K（5120B）、5K＋scale（5280B）、10K（10240B）。这里按通信行字节数构造，不要与BF16 hidden元素数混淆。Jetty的 `A+B` 表示6口端点A条、2口端点B条。

| 阶段 | 参与规模与对照 | 扫描变量 | 个数 | 希望得到的对比 |
| --- | --- | --- | ---: | --- |
| base | 64P，跨节点CLOS保持URMA，同节点FullMesh分别走URMA/MTE | 6档BS × 3种行 × jetty 8+8/16+8 × 2种FullMesh路径 | 72 | 基础Dispatch带宽、同节点路径和jetty数量的影响 |
| groups32 | 前4节点独立32P，全部URMA/全部MTE，jetty16+8 | 6档BS × 3种行 × 2种传输路径 | 36 | 独立32P基线 |
| groups64 | 64P不分组/分双32P group，全部URMA/全部MTE，jetty16+8 | 6档BS × 3种行 × 2种group配置 × 2种传输路径 | 72 | 分组收益及随数据量变化的临界点；不预设哪种必然更快 |
| ratio | 64P，完整token按比例分流，jetty16+8 | 6档BS × 3种行 × MTE 0/20/40/60/80/100% | 108 | URMA/MTE混合比例与带宽的关系，记录实际离散比例 |
| tails | 64P，整4KB/8KB包走URMA，余数走MTE，jetty16+8 | 6档BS × 下列4种行拆分 | 24 | 整包URMA＋MTE尾部的效果 |
| burst | 原burst-ready分支64P，两种模式×pack1～4 | flat64p/group32p_nodrain × pack 1/2/3/4 | 8 | 分批ready条件下的模式和构包对比 |
| 合计 | Dispatch312＋burst8 | | **320** | |

tails的4种拆分是：5120=4096 URMA＋1024 MTE；5280=4096＋1184；10240=2×4096＋2048；10240=8192＋2048。完整token分流与同一token按字节拆分是两组独立用例。

固定源码：Dispatch分支 `codex/dispatch-read-write-bandwidth`，提交 `589a3af5ca92d774a29097f712854b68c88f1afd`；burst分支 `feat/urma-24x8-burst-ready`，提交 `a54e016c952ad864da004ed8cbf51afd4aa8a45b`。本次只追加最新burst-ready 8项，不运行旧的360项节拍矩阵。完整逐例配置见 `controller/nightly_cases.json`。

burst保持原分支64P、BS256、BF16 hidden5120（每行10240B）、16+16 jetty、10＋10轮，在0/10/20µs分三批ready，对比两种模式×pack1～4。它的时序与Dispatch不同，结果分别记录。

Dispatch按相同phase、参与节点和jetty配置分批，每批最多36项，共用一次rank启动、communicator、MR、kernel及设备时钟校准。批内每例仍执行5＋5轮、重置接收区并校验数据；普通数据校验失败继续后续项。burst8项保留原分支独立启动及10＋10轮，避免改动ready时序。

每批执行上限270秒，预留约30秒停止和清理，使一次占用尽量在5分钟以内；单例120秒看门狗仍保留。完成即释放，不为凑满5分钟空占。所有节点确认本任务进程已清理后，再统一解析日志、检查64/32个rank的完整样本和校验标记，写入检查点。CPU收集与至少60秒的让出资源时间重叠。下一批每5秒检查、连续两次空闲才启动。

普通失败在末尾最多重试一次；公共环境异常、外部占用、占用无法确认或清理失败则停止。批次到时只接受已完整结束并通过校验的用例，未完成的留待续跑，不把缺失结果写为通过。全过程上限由启动配置决定，默认8小时。只清理带本任务标记且路径匹配的进程。

`state/all-nightly-<run_id>/results.csv` 是总表，含部署标识、源码提交、配置、P50耗时、各平面GB/s/卡和失败原因。`summary.json`是总进度，`failures.json`是失败清单。每个batch都有独立目录，旧日志不会被下一批覆盖。两套更细记录在 `state/dispatch-nightly-<run_id>-d/` 和 `...-b/`。原始rank日志在各节点 `suites/<提交前12位>/results/watch/`。

带宽单位为GB/s/卡，分别记录CLOS、FullMesh和total；使用各轮最慢rank耗时及对应字节账本统计，P50是测量轮的中位数，不是64卡带宽之和。保留目标/实际MTE比例、热身/采样轮数、失败原因和每次尝试日志。跨规模比较时同时看行字节数、BS、参与rank和实际发送字节量。

通过＋失败＝320且待跑为0才算跑齐；全部正确要求通过＝320，并有完整rank标记、测量样本和字节账本。构建、依赖和清单检查通过不代表已经通过NPU验证。

## 值守与结果交回

1. 正式启动前确认允许占用所需节点，执行 `./check.sh`，查看磁盘空间和 `./status.sh`。不要同时启动第二个控制器，也不要在其他节点重复运行run.sh。每批收尾会释放NPU，长时间监控不代表持续占用NPU。
2. 启动后每隔一段时间用 `./status.sh` 查看通过/失败/待跑数、当前用例和更新时间；SSH断开不影响后台控制进程，主节点重启则需要调查并续跑。
3. 公共环境错误停止后先查清原因和清理状态，不要反复重启任务或杀其他人的进程。270秒是批次执行预算，120秒是单例看门狗，另外预留停止和清理时间；8小时是总上限，不是完成时间承诺。
4. 要提前结束时执行 `./stop.sh`，等待当前批次收尾及清理完成。续跑使用status输出的原run_id；修复代码或替换产物后新建运行。
5. 交回总CSV、summary.json、failures.json、DEPLOYMENT.json、控制日志及失败项rank日志。说明“已跑齐”“全部通过”或“仍有待跑”，不能只报控制脚本退出码。

status、check、rebuild、deploy均不初始化NPU、不执行通信kernel。run才会占用NPU。环境变量只在本任务子进程内生效；不改全局CANN/驱动/SSH服务配置，不启动或重建容器。

## 修改后的重建和同步

停止运行并确认清理后，主节点可以完全使用本地源码：

```bash
./rebuild.sh dispatch       # 或burst，只做CPU编译
./deploy.sh dispatch        # 同步该套源码和产物到八节点，不跑NPU
./check.sh
./run.sh                   # 获得新的实测授权后再执行
```

重建或部分同步后会写 `NEEDS_SYNC.json`，阻止混用旧产物启动。同步完成生成新的deployment_id，旧记录仍保留。修改源码、SDK、产物、用例或测量配置后必须重新验证。仅修改调度控制时，可显式指定adopt_control_deployment采用旧检查点；控制器必须核对两次部署的源码、SDK和产物散列，以及完整用例计划和测量配置相同。旧PASS保留measured_deployment_id和measured_run_id，单独统计cases_carried，不能称为新控制版本的实测通过。整个任务目录应保留，尤其是state、logs、packages和deployments，不要只留CSV。
