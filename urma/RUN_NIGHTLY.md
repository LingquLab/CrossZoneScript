# 裸机通信测试：320项一键运行说明

代码和命令可以离开HAPI独立使用。控制机负责编译、分发、同步八节点、逐项保存结果和续跑；POD直接在宿主机运行测试，不使用容器。

**当前还不能宣称320项已具备实测条件。** Dispatch的裸机构建和八节点分发已有PASS记录；最近一次完整预检查有7台通过，剩余节点SSH认证失败。SSH key也只完成7台免密验证，`141.61.94.147` 尚未完成。burst的独立构建和全部320项准备尚未获得PASS记录。以下入口会检查这些条件，准备未通过时拒绝启动，不能靠跳过节点凑齐结果。

## 代码与固定版本

执行脚本位于 [CrossZoneScript的本会话分支](https://github.com/LingquLab/CrossZoneScript/tree/86d5bed9-315b-458c-a62c-ea3ca0b4ce55/urma)。可以下载交付ZIP，或克隆该分支后进入 `urma/`。ZIP含脚本、本文、完整用例清单和版本/散列记录，不含密码、私钥或实验结果。

| 内容 | 分支 | 固定源码提交 |
| --- | --- | --- |
| Dispatch312项 | `codex/dispatch-read-write-bandwidth` | `589a3af5ca92d774a29097f712854b68c88f1afd` |
| burst-ready 8项 | `feat/urma-24x8-burst-ready` | `a54e016c952ad864da004ed8cbf51afd4aa8a45b` |

两套源码分别构建测试程序和设备ELF。只有确认SDK源码无差异时才复用SDK安装。运行入口不修改正式算子、通信API或系统依赖。

## 测什么

BS统一为 **32、64、128、256、512、1024**，表示每个expert接收的行数，每卡6个expert；测试构造展开后的路由并跳过自身rank。

Dispatch的三档完整行字节数为 **5120、5280、10240B**，分别对应5K、5K＋160B scale、10K。全部为WRITE、URMA/MTE分核、pause=0，不使用data-as-flag。

| 阶段 | 规格与扫描 | 项数 | 每项热身＋采样 |
| --- | --- | ---: | --- |
| 基础Dispatch | 64P；BS六档×行宽三档×六口/两口jetty 8+8、16+8×同机FullMesh走URMA或MTE；跨机走URMA | 72 | 5＋5 |
| 独立32P | 节点0～3；BS六档×行宽三档×全URMA或全MTE；jetty 16+8 | 36 | 5＋5 |
| 双32P与64P对比 | 64P；BS六档×行宽三档×全URMA或全MTE×分组或不分组；jetty 16+8 | 72 | 5＋5 |
| 完整token按比例分流 | 64P；BS六档×行宽三档×目标MTE比例0/20/40/60/80/100%，剩余走URMA；jetty 16+8 | 108 | 5＋5 |
| URMA整包＋MTE尾部 | 64P；BS六档×下面四种切分；jetty 16+8 | 24 | 5＋5 |
| 原分支burst-ready | 64P、BS256、BF16 hidden5120（每行10240B）、jetty 16+16；`flat64p`/`group32p_nodrain`×pack 1/2/3/4 | 8 | 10＋10 |
| 合计 | 两套源码顺序执行，任一时刻只运行一个用例 | **320** | |

尾部切分四种：

| 完整行 | URMA部分 | MTE部分 |
| ---: | ---: | ---: |
| 5120B | 4096B | 1024B |
| 5280B | 4096B | 1184B |
| 10240B | 2×4096B | 2048B |
| 10240B | 8192B | 2048B |

burst保留原分支的节拍：0/10/20µs分别ready 256/256/1024个逻辑token，FullMesh为8槽位、7个实际peer。该项的hidden和时序与基础Dispatch不同，结果中保留来源，不能直接当成pause=0的5KB对照。

`nightly_cases.json` 列出全部320个实际用例名和配置。可以先离线查看，不连接POD：

```powershell
python .\nightly.py list
python .\nightly.py list --json > cases.json
```

## 运行条件

控制机使用Python 3.10或更新版本、Git及OpenSSH。首次准备时需能访问TileXR仓库及其Git子模块。Windows默认用计划任务保持长任务运行；Linux控制机需使用tmux前台入口。测试节点为八台aarch64 A5机器，每台8卡，CANN固定9.3.0 B076、Driver固定26.3.0.b061 B223，需要g++、CMake、make、bisheng、URMA运行库和 `mindcluster-tools`。准备时会核对版本、库依赖、设备文件、RootInfo和至少5GiB可用空间；这些CPU检查不代表NPU数据面正确性已通过。

提供绿区本地环境文档，包含同组八台节点、用户、端口和备用密码。SSH需能按已核对的 `known_hosts` 连接；程序不放宽host key检查。已验证的专用key会被优先使用，密码保留备用。环境文档和私钥不放进代码包。

所有命令使用**同一个 `--state-dir`**。新目录会从头准备；若要复用之前HAPI准备的产物与记录，指定原来的会话状态目录，不能另换目录后声称已续跑。

## 一次准备

在解压目录或仓库的 `urma/` 目录运行，替换尖括号中的值：

```powershell
python .\nightly.py prepare --host <首节点IPv4> --credential-file "<环境信息.md完整路径>" --state-dir "D:\comm-nightly-state"
```

此命令只构建、分发、生成任务目录内的RootInfo并检查完整计划，**不查询空闲、不启动NPU测试**。已有同版本、同runtime且通过的构建/部署会自动复用；部分分发失败时只补做未完成节点。SDK先在首节点构建，burst确认SDK源码一致后复用，再单独构建其测试程序。文件保存在各节点 `/tmp/tilexr-native-86d5-<提交前12位>/`，不安装系统软件或覆盖系统配置。

成功返回 `PREPARED_PAUSED`，并在状态目录下生成 `dispatch-nightly-ready-589a3af5ca92/`。Windows只注册无时间触发器的计划任务，不启动它。失败记录保存在同目录的 `summary.json` 和分步骤日志；修复环境后重跑同一命令即可。

只做宿主机依赖检查可以用 `nightly.py check`，参数与prepare相同。它返回观测结果，需要查看各节点和 `all_prerequisites_present`；退出码0本身不代表具备全部运行条件。

## 一键启动、查询、停止和续跑

确认允许长时间占用后，在Windows执行：

```powershell
python .\nightly.py start --state-dir "D:\comm-nightly-state"
```

默认通过计划任务运行，关闭控制台或HAPI Bridge后仍继续，运行期间保持Windows用户登录。没有Windows计划任务权限时，可用 `start --foreground` 在保持在线的终端运行。Windows计划任务启动路径尚未在此次绿区完成实际验证；脚本已做本地流程检查，首次运行需核对启动状态及日志。

随时查询已完成多少项和当前用例：

```powershell
python .\nightly.py status --state-dir "D:\comm-nightly-state"
```

输出包括 `run_id`、`cases_passed`、`cases_failed`、`cases_pending`、`active_suite`、`active_case` 和结果目录。尚未启动时显示0完成；查询仅读本地记录，不占用NPU。

请求当前用例收尾后停止：

```powershell
python .\nightly.py stop --state-dir "D:\comm-nightly-state"
```

续跑用status显示的旧 `run_id`，会生成新运行标识、保留历史：

```powershell
python .\nightly.py start --state-dir "D:\comm-nightly-state" --resume-run-id <旧run_id>
```

Linux控制机可在tmux里执行 `python3 nightly.py start --foreground --state-dir /path/to/state`，其他子命令相同。默认执行 `list`、`status` 或 `prepare` 都不会启动NPU；只有显式 `start` 会运行测试。

## 失败处理与有效结果

- 每项独立启动，默认120秒预算；普通用例失败或超时记录后继续，首轮结束后失败项最多额外重试一次。全过程最多8小时，包括资源等待与重试。
- SSH状态不明、外部进程进入、公共ACL/设备错误或无法确认清理完成时，停止整个任务，不继续消耗资源。仅清理匹配本次运行标签和路径的进程，不重置设备或清理其他任务。
- 第一项或扩大参与节点前，每5秒查询一次进程占用，连续两次全部空闲才启动。每项仍重新检查，各节点启动时再检查本机8卡。
- 每完成一项立即保存检查点和失败原因。续跑复核提交、runtime和旧进程清理，跳过通过项，只补中断项和仍有重试额度的失败项。
- 每项必须有全部参与rank的通过标记、5或10轮完整测量、有效耗时和正确字节账本；不能只看进程退出码。

## 看哪些输出

| 位置 | 内容 |
| --- | --- |
| `all-nightly-<run_id>/summary.json` | 总进度、当前阶段、通过/失败/待跑计数、停止原因 |
| `all-nightly-<run_id>/results.csv` | 合并总表，区分Dispatch/burst和各自源码提交 |
| `all-nightly-<run_id>/failures.json` | 失败项和原因 |
| `dispatch-nightly-<run_id>-d/`、`...-b/` | 两套详细检查点、配置、结果、每次尝试记录 |
| POD测试根目录 `results/watch/<run_id>/<attempt>/` | 每个rank原始日志、逐例JSON、耗时、账本与burst trace |
| 准备目录 `scheduled-console.log` | Windows长任务的控制台输出 |

CSV的主要指标是P50耗时和P50有效带宽（CLOS、FullMesh、总计，单位GB/s/卡）、URMA/MTE实际字节数、目标与实际MTE比例、失败原因及尝试次数。每轮用参与rank的最慢耗时计算带宽，再对测量轮次取P50；数值为每卡归一化，不是只运行一个rank的带宽。实际token分流比例受整数路由影响，以字节账本为准。

burst同时保留原分支的均值带宽、active带宽、尾部耗时和doorbell数，并单列P50。CLOS和FullMesh使用整轮耗时，不应当作各链路独占峰值。最终是否跑齐以 `cases_passed + cases_failed = 320` 且无待跑项为准；是否全部正确还需 `cases_passed = 320`，并保留全部日志和配置。
