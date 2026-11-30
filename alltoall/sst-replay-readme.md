# TileXR AllToAll SST 复现包

解压后从 `sst-switch-instruction-logs.md` 查开关、指令和首次异常。`replay-cases.json` 记录每个 case 的设备对象 SHA-256、原始日志、dump 数量、运行参数和预检结果。`cases/<组名>` 保留对应宿主机绑定目录的结构，包含 0/1 两侧的原始 suite、已经生成的输入、设备 `.o`、模型和 workload 配置、golden、已有 dump 和运行日志。

## 用现成输入启动 SST

使用 Linux arm64 上的原 SST 镜像 `sha256:19e063d4eebab9785ad24b175ee1567dfb24c1180698f67fe0ab32a731a19cd5`。镜像内的 SST 可执行文件、模型库和 `/opt/sim` 安装资源由环境快照校验。运行会写新结果，先解压到新的工作目录。在解压后的目录执行以下命令可启动 LR8 8P 不分段的故障侧。

```bash
case_root="$PWD/cases/split-write-0"
image=sha256:19e063d4eebab9785ad24b175ee1567dfb24c1180698f67fe0ab32a731a19cd5

docker run --rm --network none --runtime=ascend \
  --ipc=shareable --shm-size=64m --ulimit nofile=524288:524288 \
  --mount "type=bind,src=$case_root,dst=/work" "$image" \
  python3 -B /work/8p-suite/case_tools.py run --threads 32 --timeout 600
```

其他 URMA 组使用同样的命令，以 `replay-cases.json` 中的 `suite`、`threads` 和 `simulation_timeout` 为准。`case_tools.py preflight` 只校验输入和环境。`case_tools.py run` 会将已有的 `bin`、`OUTPUT`、`dumps` 移到新 run 的 `previous` 目录后启动模型。完整的既有结果仍可从原 ZIP 解压取回。

Memory No-Gate 的三个组使用各自原始 `suites/memory_direct_schedule_no_gate`。下列命令运行最初失败的对象。写出的新日志和 SST 输出位于这次解压的目录内。

```bash
case_root="$PWD/cases/memory-first-failure"
image=sha256:19e063d4eebab9785ad24b175ee1567dfb24c1180698f67fe0ab32a731a19cd5

docker run --rm --network none --runtime=ascend \
  --ipc=shareable --shm-size=64m --ulimit nofile=524288:524288 \
  --mount "type=bind,src=$case_root,dst=/work" \
  --workdir /work/suites/memory_direct_schedule_no_gate "$image" \
  bash -c 'source /opt/sim/cann-env.sh && source /opt/sim/sst-env.sh && exec timeout 900 sst -n 64 ./test_UBusSim.py' \
  >memory-no-gate-replay.log 2>&1
```

## 分析已有日志与 dump

- URMA 模型日志在 `runs/<时间>/sim.log`，同目录的 `run.json` 记录退出码及校验情况。suite 下的 `execution.json` 和 `runner.log` 记录 UniTest 设备侧结果。原始 dump 保留在各自的 `bin`、`OUTPUT`、`dumps`。
- Clos 4+8 和 LR8 16P 原生 queue state 的超时侧缺最终 `bin`。Clos 的失败现场保留了 rank 0 指令 dump。Shared Jetty 32 writer lane 超时侧也缺最终 `bin`，同组的 `jetty-ub-diagnostic` 保留了另外一轮的 UB 诊断 dump。
- Memory No-Gate 首次 SST 退出 `-11` 时，没有逐 rank 输出。原日志和进程回执在 `cases/memory-first-failure/results/memory_direct_schedule_no_gate/run`。两份后续通过的复跑中有逐 rank 回执和输出。
- `sdma-disabled-loader` 可复现现有 loader 触发的 SQ 预热检查错误 `7`。完整 SDMA 数据搬运还需要仿真侧提供有效的队列、RTSQ doorbell 和完成记录映射。
