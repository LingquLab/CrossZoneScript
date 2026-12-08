# POD 空闲窗口执行

## 完整258项夜间准备

`pod_prepare_dispatch_nightly.py` 接收 `host`、`credential_file`、TileXR `revision`、已验证的 `sdk_revision` 和本次 CrossZoneScript `controller_revision`，按固定提交构建 `urma_bench` 与设备ELF，部署到八节点并核对散列、版本、依赖、RootInfo和完整dry-run。SDK源文件相同时复用已有安装。`reuse_staged=true` 只用于构建与分发已通过、仅需重新核验的同一提交。此入口不会启动空闲监控或NPU用例。

构建通过而部分节点分发失败时，传 `reuse_build=true`：要求同一提交已有构建PASS记录和散列一致的本地部署包，只向未通过节点重传与准备，然后重新核验八节点。SSH仅在明确认证失败、远端尚未执行且没有stdout时，间隔5秒再连接一次；已开始执行的命令或网络中断不会自动重放。

成功后在会话目录 `dispatch-nightly-ready-<revision前12位>/` 保存 `cases.json`、八节点检查记录、带散列的 `runner/`、启动配置、`start-nightly.py` 与 `run-nightly.cmd`，状态为 `PREPARED_PAUSED`。

夜间由用户运行 `python start-nightly.py --start`，或在绿区Windows启动 `run-nightly.cmd`。不带 `--start` 只打印暂停状态。该命令在前台运行，终端需要保持在线；不使用HAPI session job运行测试。

执行顺序为base72、groups32 36、groups64 72、ratio54、tails24，共258项、6批、每项5＋5轮。独立32P只使用节点0～3，其余阶段使用8节点；每批开始前每5秒读取占用，连续两次参与卡全空闲才启动。夜间入口允许用户已授权的连续占用，每批最长1800秒，和下文的180秒短窗口入口分开。

每项原始结果立即落盘，每约15秒提取结构化结果。payload校验失败由benchmark同步跳过并继续；通信超时、设备或ACL错误结束当前批，清理本次标签及路径匹配的进程后继续其他批。无法确认清理完成则停止。未开始或中断的项保留pending；只有明确校验失败才计failed，全部参与rank均确认且样本完整才计passed。最终概况保存在 `dispatch-nightly-<run_id>/summary.json`。续跑使用新运行标识，并传 `start-nightly.py --start --resume-run-id <旧run_id>`；不重新运行已确认通过或校验失败的项。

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
