# 独立执行入口

[RUN_NIGHTLY.md](RUN_NIGHTLY.md) 给出完整320项、固定源码版本、裸机条件、命令和结果说明。`nightly.py`/`nightly.cmd` 可脱离HAPI执行 `list`、`check`、`prepare`、`start`、`status`、`stop`，`start --resume-run-id` 支持续跑。`nightly_cases.json` 为离线完整清单。准备与状态查询不会启动NPU；当前环境尚未全量准备通过。

# POD 空闲窗口执行

## 夜间320项准备与执行

`pod_prepare_dispatch_nightly.py` 接收 `host`、`credential_file`、Dispatch `revision`、已验证的 `sdk_revision` 和本次 CrossZoneScript `controller_revision`。Dispatch312项来自 `codex/dispatch-read-write-bandwidth`，另8项来自 `feat/urma-24x8-burst-ready` 的固定提交 `a54e016c952ad864da004ed8cbf51afd4aa8a45b`。两套源码分别构建、部署和核对散列；只有SDK源码路径无差异时才复用已有SDK安装。准备阶段不启动NPU或空闲监控。

| 顺序 | 场景 | 项数 | 规格与扫描 |
| --- | --- | ---: | --- |
| 1 | Dispatch基础 | 72 | BS六档×行宽三档×jetty 8+8/16+8×同机URMA/MTE；64P |
| 2 | 独立32P | 36 | BS六档×行宽三档×全URMA/全MTE；节点0～3 |
| 3 | 双32P/64P | 72 | 上述36项×分组/不分组；64P |
| 4 | 完整token分流 | 108 | BS六档×行宽三档×MTE 0/20/40/60/80/100%；64P |
| 5 | URMA整包＋MTE尾部 | 24 | BS六档×四种4KB/8KB切分；64P |
| 6 | burst-ready | 8 | BS256、hidden5120 BF16（每行10240B）、jetty16+16、两种模式×pack1/2/3/4；64P |

Dispatch的BS为32/64/128/256/512/1024，行宽为5120/5280/10240B；每项5轮热身＋5轮采样，WRITE、分核、pause=0，无data-as-flag。burst沿用原分支10＋10轮，在0/10/20µs分别ready 256/256/1024个逻辑token；两种模式是 `flat64p` 与 `group32p_nodrain`，FullMesh按8槽位计、7个实际peer。这是原分支的stage节拍实验，与Dispatch结果分开汇总。

准备依次完成CANN构建、八节点文件分发、版本/依赖/RootInfo/磁盘检查、312项dry-run和burst八项命令核验。构建通过后某些节点分发失败，可用 `reuse_build=true` 只重传未通过节点。Dispatch的 `reuse_staged=true` 仍要求同提交已有分发PASS；burst对应参数为 `reuse_burst_build`、`reuse_burst_staged`、`resume_burst_failed`。SSH仅在认证失败且远端尚未执行时，间隔5秒重试一次。

如果只有个别节点的CPU预检查因认证失败而未完成，可在同提交、同runtime、同产物的前提下传 `reuse_preflight=true` 和上次 `resume_preflight_controller`，复用已通过节点，只补查失败节点。运行前仍会重新核验所有参与节点；这份准备记录不代替启动前占用检查。

准备通过后，`dispatch-nightly-ready-<Dispatch提交前12位>/` 保存两套实际用例清单 `cases.json`、八节点检查、带SHA256的 `runner/`、启动配置、`start-nightly.py`、`run-nightly.cmd` 和计划任务配置，状态 `PREPARED_PAUSED`。Windows只注册当前用户拥有、无时间触发器的任务，不启动任务。注册失败会使准备失败。

用户允许长任务后，在绿区Windows执行 `run-nightly.cmd`，由计划任务运行并保存 `scheduled-console.log`；关闭终端或Bridge后任务仍继续，运行期间保持Windows用户登录。计划任务不依赖HAPI session job，运行中阻止系统自动睡眠，结束后恢复。`python scheduler.py` 查看状态；`python scheduler.py --stop` 请求当前用例收尾后停止。单次任务最多8小时，计划任务9小时上限用于收尾。并发仅一个用例，另有会话级锁防止重复启动。

**每项独立建链与运行**，单项预算120秒，普通用例失败或超时记录后继续，首轮结束后失败项最多重试一次。ACL/设备/公共依赖错误、SSH状态不明、外部进程进入或无法确认清理完成时立即停止整个任务。启动第一项或扩大参与节点前，5秒查询一次、连续两次空闲才启动；连续测试期间每项仍重新查询，并由各节点再次检查占用。只清理本任务标签且路径匹配的进程，不重置设备，不清理其他作业。

每完成一项立即保存 `summary.json`、`results.csv`、`failures.json`、`attempts.jsonl`，原始rank日志保留在容器测试目录。必须核对全部参与rank的通过标记、5或10个完整测量样本、64/32个rank的耗时维度、有限正数耗时以及字节账本；退出码为0不足以判定成功。CSV包含源提交、BS、行宽、jetty、传输方式、目标/实际MTE比例、P50耗时、CLOS/FullMesh/总GB/s/卡及失败原因。burst另保留原分支均值带宽和trace，并补充P50，二者指标名称分开。

随时执行 `status-nightly.cmd` 或 `python status-nightly.py` 查询总数320、通过、失败、待跑、当前套件/用例、更新时间及结果目录。查询仅读取本地检查点，不连接POD，不占用NPU；尚未启动时显示零完成和准备状态。

当前使用 `runtime=host` 裸机模式：CANN为宿主机 `/usr/local/Ascend/cann-9.3.0`，源码、SDK安装、ELF、动态库与日志都放在 `/tmp/tilexr-native-86d5-<提交前12位>/`。构建、分发、启动及结果提取均直接执行宿主机命令，不调用Docker，也不安装或修改系统软件。先在首节点编译SDK，burst分支确认SDK源码一致后复用该安装，再单独构建其测试程序。Python3.11没有tar安全过滤API时，解包前先拒绝绝对路径、向上路径和非普通文件/目录。

`runtime=container` 为旧容器路径，保留供已有任务使用。缓存与断点记录核对runtime，不能将容器产物检查记录直接当成裸机准备通过。两种执行模式使用同一套用例、超时/重试/续跑与结果校验逻辑。裸机准备仍只做CPU构建、依赖和dry-run检查，NPU通信尚需正式测试确认。

总结果在 `all-nightly-<run_id>/`，各套详细检查点在 `dispatch-nightly-<run_id>-d/` 与 `dispatch-nightly-<run_id>-b/`。续跑使用新run_id，`start-nightly.py --start --resume-run-id <旧run_id>`；复核相同提交、旧控制器已退出和旧任务进程清理后，跳过通过项，补齐中断项及尚有重试额度的失败项。CPU准备与模拟检查不代表真实32/64P通信已通过。

## 先准备，保持暂停

`pod_prepare_dispatch_paused.py` 只复核已部署的固定提交：八节点容器、二进制散列、CANN/Driver 版本、动态库依赖、RootInfo 和 72 项矩阵 dry-run。它不查询占用、不初始化 NPU、不启动用例或监控。参数包括 `host`、`credential_file`、`revision` 和本次 CrossZoneScript 的固定 `controller_revision`。

成功后在会话目录的 `dispatch-ready-<revision前12位>/` 保存：

- `summary.json`：八节点检查记录和 `PREPARED_PAUSED` 状态。
- `cases.json`：按 jetty 分组的 72 项实际用例名称。
- `runner/`：已检查语法、保存散列的执行脚本及其依赖。
- `start-args.json`：5 秒轮询、两次空闲、180 秒窗口、60 秒间隔的启动配置。
- `start-prepared.py`：不带参数只显示暂停状态；用户恢复测试后，加 `--start` 才会启动监控与短窗口执行。

启动时仍复核各节点依赖并检查空闲，不需要重新编译或分发。准备通过只说明产物和启动条件已备齐；实际通信与数据正确性由之后的 NPU 用例验证。此前运行异常需另读保存日志确认原因，不能以 dry-run 通过代替运行验证。

## 短窗口执行

`pod_watch_dispatch.py` 在环境文档指定的同组八节点准备固定版本，然后等待 64 卡全部无进程，分短窗口运行基础 Dispatch WRITE 的 72 项。每项 5 轮热身、5 轮采样，不使用 data-as-flag；同一窗口、同档 jetty 内复用建链。

通过 session Git EXEC 传入：

```json
{
  "host": "<seed-ip>",
  "credential_file": "<green-local-environment-document>",
  "revision": "<TileXR-full-commit>",
  "sdk_revision": "<previous-verified-SDK-commit>",
  "run_id": "<unique-run-id>",
  "monitor_seconds": 28800,
  "window_seconds": 180,
  "reuse_staged": true
}
```

首次准备时不设置 `reuse_staged`，脚本按固定提交 fetch、构建和部署；只有 SDK 源码路径无差异时才复用旧安装。`reuse_staged=true` 要求该固定提交已有部署 PASS 记录，随后仍检查各节点二进制散列、依赖和 RootInfo。RootInfo 复制到测试目录，或用主机已有 `mindcluster-tools` 生成到测试目录，不覆盖系统配置。缺少生成工具、版本不符或依赖失败时停止准备。

每 5 秒发起一轮占用查询，连续两次全部空闲才启动；慢查询按实际结束时间继续，不并发堆积轮询。启动时每个节点再检查本机八卡。每个窗口默认执行预算 180 秒，最多可配置 210 秒，另留清理时间，将 NPU 占用控制在约 3–4 分钟内。窗口可以完成多项；结束后释放本次进程，至少间隔 60 秒，再重新累计两次空闲。只有用户另行授权才能安排长时间连续占用；本入口不支持绕过短窗口上限。

任务在 Bridge 的前台 EXEC 中运行，执行预算需要覆盖准备、监控窗口和收尾；不创建独立后台任务，Bridge 必须保持在线。

运行中若出现其他进程或占用无法确定，则停止本次带 `TILEXR_TEST_RUN_ID` 标记且命令路径匹配的进程，不重置 NPU、不清理其他作业。每项原始结果立即刷新到 rank 日志，每约 15 秒保存本节点已完成项的结构化结果。窗口结束后，只有全部 64 个 rank 确认通过的用例才记为通过；只有明确的 `URMA_CASE_FAIL` 才记为校验失败。未开始或因窗口结束而中断的用例保留为待运行。已通过、已校验失败的项后续跳过。payload 校验失败由 benchmark 同步跳过并继续；通信、设备异常和无法确认的节点状态停止测试，避免反复占用。连续两个没有任何进展的窗口也会停止测试，独立只读监控可继续运行。

状态保存在会话目录的 `dispatch-watch-<run_id>/heartbeat.json` 和 `summary.json`，详细日志及逐项结果保留在绿区。另发同入口 `action=status` 可读心跳；`action=stop` 会请求停止等待并清理本次进程。相同 `run_id` 禁止重新执行，只允许查状态或停止，避免不确定时重放。续跑需新建 `run_id`，传入旧 `resume_run_id`；只接受版本相同且八节点已确认清理的旧记录，跳过其中已完成项。

命令退出码非零代表准备失败、用例失败、资源等待到期或取消等未完成状态。Bridge 不回传失败命令正文时，只读保存的心跳和结果，不能据此重跑测试。HAPI 摘要只返回版本、计数和节点状态；凭据与完整日志不回传。

## SSH key

用户明确授权后，`pod_install_ssh_key.py` 在绿区执行机的 `.ssh` 下生成或复用专用 Ed25519 key。私钥留在绿区并限制本机访问权限，公钥以追加方式写入环境文档中八个节点当前用户的 `authorized_keys`，保留已有key和密码登录；不修改sshd配置，不重启服务。逐机验证强制使用该key、BatchMode及严格host key检查，禁用密码与连接复用，只有完成验证的目标才写入本地认证登记表。

后续 `PodTransport`、源码准备和SCP分发优先使用已验证key，并保留文档密码备用。`ssh_auth=password` 可显式使用原认证；`ssh_auth=key` 仅接受已验证目标且不回落密码。安装器只输出指纹和八节点结果，不回传私钥或密码，不启动构建、容器、监控或NPU；`action=status` 仅读取安装结果。夜间启动包包含认证选择模块，保持独立快照可运行。
