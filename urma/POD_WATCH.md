# POD 空闲窗口执行

`pod_watch_dispatch.py` 在环境文档指定的同组八节点准备固定版本，然后等待 64 卡全部无进程，运行基础 Dispatch WRITE 的 72 项。每项 5 轮热身、5 轮采样，不使用 data-as-flag；每档 jetty 只建链一次。

通过 session Git EXEC 传入：

```json
{
  "host": "<seed-ip>",
  "credential_file": "<green-local-environment-document>",
  "revision": "<TileXR-full-commit>",
  "sdk_revision": "<previous-verified-SDK-commit>",
  "run_id": "<unique-run-id>",
  "monitor_seconds": 28800
}
```

脚本按固定提交 fetch、构建和部署；只有 SDK 源码路径无差异时才复用旧安装。RootInfo 复制到测试目录，或用主机已有 `mindcluster-tools` 生成到测试目录，不覆盖系统配置。缺少生成工具、版本不符或依赖失败时停止准备。

每 60 秒读取占用；所有节点空闲后再确认一次。任务在 Bridge 的前台 EXEC 中运行，执行预算需要覆盖准备、监控窗口和两个批次；不创建独立后台任务，Bridge 必须保持在线。

每节点启动前再检查本机八卡。运行中若出现其他进程或占用无法确定，则停止本次带 `TILEXR_TEST_RUN_ID` 标记且命令路径匹配的进程。只重试资源冲突导致的未完成项，最多三次；已由全部 rank 确认通过的项跳过。payload 校验失败由 benchmark 同步跳过并继续，设备或通信异常停止批次，不重置 NPU、不清理其他作业。

状态保存在会话目录的 `dispatch-watch-<run_id>/heartbeat.json` 和 `summary.json`，详细日志及逐项结果保留在绿区。另发同入口 `action=status` 可读心跳；`action=stop` 会请求停止等待并清理本次进程。相同 `run_id` 禁止重新执行，只允许查状态或停止，避免不确定时重放。

命令退出码非零代表准备失败、用例失败、资源等待到期或取消等未完成状态。Bridge 不回传失败命令正文时，只读保存的心跳和结果，不能据此重跑测试。HAPI 摘要只返回版本、计数和节点状态；凭据与完整日志不回传。
