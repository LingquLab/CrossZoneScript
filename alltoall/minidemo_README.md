# TileXR AllToAll SST 复现用例

`cases.json` 给出每个问题对应的原算子运行、设备对象和已验证的 demo。`SHA256SUMS` 可用 `sha256sum -c SHA256SUMS` 校验。新运行使用 UBusSim 日志等级 2、V310 日志等级 0。原历史回执保留当时的配置。

## 每个问题从哪里看

| 问题 | 原算子用例 | 先检查的行为 |
| --- | --- | --- |
| `MTE_QUEUE_STATE` | LR8 16P 关闭超时，开启通过 | 单卡 `queue-native` 固定写 GM `0x1b0005000`，两次 `ld_dev` 返回旧值，末次 MTE 读到新值。`queue-mte` 对照读回 `[0,1,2,2]`。 |
| Shared Jetty | 8P 32 writer lane 对照 2 writer lane | 单卡 `jetty-32` 和 `jetty-2` 跑同一个 `VF_CALL<BuildJettyPeersBatch>`，看首批 32 个 UB WQE slot 的写入。这两个 demo 不提交 UDMA。 |
| `MTE_COPY` / SDMA | LR8 8P 使用现有 loader，0 侧 golden 失败，1 侧通过 | 单卡 `sdma-disabled` 直接调用 `SDMAPrewarmSqPages`，固定 `CommArgs.extraFlag=0` 和空 SDMA workspace，返回状态 7。真 SDMA SQE 提交、完成记录和 copyout 需要有效 SDMA loader。 |
| `SPLIT_UDMA_WRITES` | LR8 8P，516 B/peer，关闭后 golden 在 rank 0 失败，开启通过 | 双卡只运行 rank 1→0 的一段 516 B payload。0 侧提交 1 条 WQE，首个错误在偏移 508，实际 `0x00`，期望 `0x4c`。1 侧提交 3 条 WQE，516 B 全部匹配。|
| `SPLIT_SQ_FETCH` | Clos 4+8 16P，关闭超时，开启通过 | 双卡固定 rank 0→1 和 5 条 8 B WRITE。SQ 首地址低 9 位为 448，一次发布 5 条超时，按 1+4 发布通过，接收的 40 B 与 golden 一致。 |
| `CQ_GM_DOORBELL` | LR8 16P 两侧均通过 | 双卡复用同一段 516 B payload，`cq-mmio` 和 `cq-gm` 均提交并完成 3 条 WQE。CQ 容量回收仍需要填满后回绕并验证下一轮提交。 |
| Memory No-Gate | 64P，历史有一次 SST 退出 −11，随后同对象通过 | 保留失败现场和对照。失败现场只写出了模型日志及进程回执。 |

## 运行 demo

在 Linux arm64 上用原 SST 镜像和同版配套模型。镜像 ID 为 `sha256:19e063d4eebab9785ad24b175ee1567dfb24c1180698f67fe0ab32a731a19cd5`。先复制要运行的 demo 目录到可写位置，保留归档里的原始日志。用自己的镜像标签替换下面命令中的 ID，需要同时保留对应的镜像内容。

```bash
case_dir="$PWD/cases/queue-state/demo/queue-native"
image=sha256:19e063d4eebab9785ad24b175ee1567dfb24c1180698f67fe0ab32a731a19cd5
docker run --rm --network none --runtime=ascend \
  --ipc=shareable --shm-size=64m --ulimit nofile=524288:524288 \
  --mount "type=bind,src=$case_dir,dst=/work/case" "$image" \
  bash /work/case/run.sh
```

每个目录的 `probe.o`、`workload.yml` 和 `*.bin` 固定设备入口、GM 地址和输入，无需 Host 输入生成。双卡 demo 沿用对应原算子的两份固定 loader 上下文。原始运行的日志在 `sim.log`，已有输出在 `bin/`，重跑日志在 `replay/sim.log`。也可以直接对归档里的 dump 执行 `python3 check.py`。`matches=true` 表示重现了 `expected.json` 中指定的观察值，正确行为同时记录在 `correct_behavior` 字段中。SQ 超时侧保留截止超时前的日志和可用 dump，重跑以退出码 124 检查超时。

`check.py` 按每个 512 B 页的归属 die 取数据，使用部署中的 `bit9 ^ bit16 ^ bit23` 规则。Shared Jetty 用定值覆盖整个 UB，再按 64 B WQE 比较 sentinel。

## 回放原算子

每组位于 `operator-runs/<组名>/`。`original` 保留归档的设备、输入、运行和流水证据。存在 `ubsim2-v3100` 时，其中的 `handoff.json` 给出新运行结果，原算子参数和日志路径可从 `cases.json` 查到。

把需要的 `ubsim2-v3100` 或 `original` 目录挂载到镜像内 `/work`。对于 URMA，执行 `python3 -B /work/<suite>/case_tools.py run --threads <threads> --timeout <timeout>`。将 `<suite>`、`<threads>` 和 `<timeout>` 替换为 `cases.json` 中的值。Memory 用例在对应 `suites/memory_direct_schedule_no_gate` 目录下加载 `/opt/sim/cann-env.sh` 和 `/opt/sim/sst-env.sh`，再执行 `sst -n 64 ./test_UBusSim.py`。
