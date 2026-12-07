# Bridge 403 待发队列恢复：可交给其他蓝区对话复用

## 已验证的结论

当绿区 Bridge 仍能接收蓝区命令，但回传消息持续出现以下日志时，可以由蓝区下发恢复 EXEC，让仍在运行的绿区 Bridge 自动处理。此次成功恢复没有要求绿区手动操作。

```text
POST route=messages status=403
Outbound messages retained for retry (HAPI HTTP 403)
```

本方法针对已经确认的当前会话 outbox 队首阻塞场景。仅凭 HTTP 403 不能断定所有故障都属于积压；如果连入站命令也无法接收，或错误发生在 auth/open 阶段，这条恢复通道就不能直接使用。

## 恢复步骤

1. 蓝区准备并下发一个恢复 EXEC，设置 `ai_review=false`、`need_ack=false`。关闭启动回执，减少新增待发消息。
2. 绿区脚本定位当前会话工作目录中的 `bridge.sqlite3`，验证目录 UUID、协议和 outbox 表结构。
3. 在 SQLite 写事务中读取当前全部 `outbox.sent=0` 记录，完整备份 `rowid、id、text、sent、created`。备份正文留在绿区。
4. 将备份落盘，读回比较记录，并生成、校验 SHA-256。备份失败就回滚，不清理队列。
5. 只删除本次已备份、仍为 `sent=0` 的记录。保留已发送消息，以及 `tasks、inbox、meta`、执行日志和回执。
6. 提交事务后，只返回一条短摘要。收到这条短回执，才能确认回传已经恢复。

这一步会让被清理的原始待发消息停止自动回传，但其完整内容保存在绿区备份中，原始执行日志也仍然存在。后续需要结果时，从备份或执行日志提取少量必要字段，再回传短摘要。

## 通用脚本

脚本位于 CrossZoneScript 仓库的 `bridge/recover_outbox.py`，只依赖 Python 标准库。

- [固定版本脚本（GitHub）](https://github.com/LingquLab/CrossZoneScript/blob/d2851253bb8d689eb08304df20da7d75b36f1299/bridge/recover_outbox.py)
- 本地路径：`/data/dhp/megaMoe/crosszone-session-ceab9981/bridge/recover_outbox.py`
- 脚本固定 commit：`d2851253bb8d689eb08304df20da7d75b36f1299`。

它接受：

```json
{
  "session": "当前 HAPI 会话 UUID",
  "recovery_id": "queue-403-日期-唯一编号"
}
```

脚本从 `Path.cwd()` 定位状态目录，要求目录名与 `session` 完全一致，并拒绝重复使用已有恢复收据的 `recovery_id`。

其他蓝区对话使用 Git EXEC 时，需要把通用脚本放入**它自己的会话 UUID 分支**，提交并推送后引用该分支可达的固定 commit。不能直接把本会话的 commit 填入另一个会话的 Git EXEC。

## 可复制的下发模板

替换以下占位符后发送。协议消息必须从 `CROSS_ZONE` 开始，前面不要添加说明文字。

````text
CROSS_ZONE
```json
{
  "protocol": "cross-zone/v3",
  "type": "EXEC",
  "event_id": "blue-outbox-recovery-唯一编号",
  "task_id": "bridge-outbox-recovery",
  "iteration": 1,
  "execution": {
    "git": "session",
    "commit": "当前会话分支已推送的40位commit",
    "entry": "bridge/recover_outbox.py",
    "args": {
      "session": "当前会话UUID",
      "recovery_id": "queue-403-日期-唯一编号"
    }
  },
  "execution_timeout_seconds": 60,
  "ai_review": false,
  "need_ack": false
}
```
````

`event_id`、`task_id`、`recovery_id` 的实际值使用 ASCII 字母、数字、点、下划线或连字符。重复恢复应先查旧回执和备份，不能因为没收到回复就直接重放清理。

## 如何确认成功

确认新回执已经送达，并包含：

```json
{
  "recovery": "BACKUP_VERIFIED_AND_UNSENT_CLEARED",
  "removed": 1,
  "pending_after_transaction": 0,
  "backup_verified": true,
  "execution_records_preserved": true,
  "tests_started": false
}
```

`pending_after_transaction=0` 是清理事务完成时的快照。新的恢复回执及其他正常消息随后仍会入队。不要把历史大段日志重新加入 outbox，否则可能再次堵住回传。

如果仍然没有结果，先只读检查恢复任务的 `execution.json`、`stdout.log` 和 `outbox-recovery/<recovery_id>.json`，确认是否执行过。保留 `.state`、原备份和任务去重记录。

## 本次真实成功记录

- 会话：`ceab9981-e8ff-4a9d-8d06-d163717b5c6f`。
- 日期：2026-12-07。
- 恢复任务：`bridge-outbox-recovery/1`，退出码 0。
- 已完整备份并清理 1 条未发送消息，清理时待发数降为 0。
- 备份校验通过，短回执成功返回；随后另一条只读短摘要也成功返回。
- 被阻塞的是 `pod-sentinel-hccl-evidence/1` 的 RESULT。
- 原始成功脚本 commit：`6109d5e9abe9b28b6bfb25f64541d30b8dd74bf5`。
- 绿区备份：`outbox-recovery/queue-403-20261207-1-pending-b38fbe974fbf480aac32bd3216ceb992.json`。
- 备份 SHA-256：`37bbff6e3bc9514326072b3a677488f72c09a248be6bba385a34d84fef40a630`。
- 本次没有启动 NPU 测试，也没有修改其他任务。

真实恢复记录验证的是专用脚本及上述方法。通用脚本另做了本地 SQLite 回归验证，尚不能宣称已经在其他绿区会话实际恢复过。

这份说明只记录 Bridge 消息回传恢复。Sentinel 的 HCCL 问题仍需另行定位，不能把消息回传成功当作算子测试通过。

## 可直接贴给另一个对话的话

> 请读取 `/data/dhp/megaMoe/docs/bridge-403-outbox-recovery.md`。本次已验证成功的方式是：蓝区下发 EXEC，由仍能接收命令的绿区 Bridge 自动完整备份并校验当前会话未发送 outbox，随后只清理已备份的待发记录，回传短摘要。设置 `need_ack=false`，保留执行日志、任务记录和去重状态；使用当前会话 UUID，不重跑原测试。通用脚本是 CrossZoneScript 的 `bridge/recover_outbox.py`。
