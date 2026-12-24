# 512 B 本卡 SDMA 下发消融

仅测 HBM 到 HBM。固定 32 条通道、步长 4096 B、独立反序目的地址。只在独立工作区和新队列使用，整个用例独占，禁止其他生产者、跨进程复用或重放预构镜像。sro/dro 均为 0。历史 3.700 µs、122.448 ns/包只作参考，差值以本轮同一主核二进制内的 B0 或 B0_batch 为准。

| mode | 组别 | AIV | sqes / count 每通道 | 与同组基线的差异 |
|---|---|---|---|---|
|0|B0|32|1 / 1|issue32 单笔，每通道先发一笔数据，再独立发完成标记|
|1|A1|32|1 / 1|计时前在 UB 填常量，计时内校验请求并更新 taskId、src、dst|
|2|A2|32|1 / 1|保留完整构建，固定单次 64 B MTE3 写 SQ，去掉拆分分支，提前暂存门铃值|
|3|A3|32|1 / 1|准备核预写实际 SQ 并清理缓存，主核只计数据门铃及发布同步|
|4|B0_batch|8、32|128 / 1600|issue32 逐条清零和完整构建，按圈回收，窗口 2|
|5|M1|8、32|128 / 1600|每通道每槽预置 127 个数据模板，保留完成 SQE 的完整构建|
|6|M2|8、32|128 / 1600|预构所有数据和完成 SQE 到 GM，计时内用 MTE2 装入 UB，保留代次发布、清理和回收|

A1、A2、A3 分别对照 B0，M1、M2 分别对照同核数 B0_batch。共 10 个配置，至少两对，每对独立新建两次，第一对关→开，第二对开→关，共至少 40 次。每次记录 mode、diag、重复号、顺序、实际入口参数、哈希、设备事件及原始输出。模式来自启动记录，不能从旧版 256 B Result 反推。建议反转第二轮组别顺序。不要与性能采集并行占卡。

## 链接后资源检查

首次 B0 在预热通过后被运行时 EE1017 拒绝，未得到主核结果。旧版在本地 x86_64 CANN 9.2.0 链接后的主入口 UB 节为 328,256 B，和 31537 的错误记录一致。本地符号表显示 14 个互斥的 mode/diag 特化各有独立数组，12 × 16 KiB 加 2 × 64 KiB，另有 576 B 小对象。仅核算占用最多的分支会漏掉其余特化。

现由主入口为每个 AIV 一次分配 64 KiB，向所选分支传递同一缓冲指针。各核仍私有，M1 的四通道双槽不重叠。保留门铃暂存、回读和同步。本地最终 ELF 的 UB 节与入口元数据均为 66,112 B，prepare 为 0。该数值仅适用于本地构建，不能替代目标机核验。

在注册前运行 `python3 -B check_elf.py /path/to/kernel.bin`，只接受退出码 0。保存输出、编译参数、反汇编与实际加载文件哈希。脚本交叉检查 CANN 9.2 纯向量核 ELF 中的入口符号、参数长度、资源节及元数据标签 7。允许 prepare/main 两入口 32/56 B，或末尾附 16 B 时钟入口。启动端另行确认 dynamicShareMemSize 为 0、mode 位于偏移 52。静态上限 262,144 B，无法识别、资源超限或哈希不一致均停止。检查旧版应报 328256 > 262144。远端应先验证 B0 首例，全部校验通过再继续，保留原失败目录。

## 启动与校验

沿用 issue32 的独立 C++14 主机运行器、设备事件、空闲检查、资源检查、时钟校准、超时及失败即停流程。保持相邻目录布局。主机引入本目录 check.h 和 ../rr32/validate.h。纯向量核分别编译 warm.cpp 和 kernel.cpp，后者同时包含准备与主入口。沿用 -xcce --cce-aicore-only --cce-aicore-arch=dav-c310-vec -DCATLASS_ARCH=3510 -O2 -std=gnu++17 及原有栈、缓存和链接参数。注册 ELF AIVEC，使用 rtKernelLaunchWithFlagV2，禁用主机模拟头。记录编译依赖及 UB、栈资源，M1 单核最多 4 通道 × 2 槽 × 128 条 × 64 B，即 64 KiB 主缓冲。核对各入口符号、运行时真实驱动和原始头文件。

1. 用 issue32::Allowed(config, mode) 限定合法组合。每次分配 64 B 对齐且全清零的 issue32::arenaBytes 字节作为 scratch，所有模式相同。前 8192 B 为完成记录，随后 2048 B 为票据，余下 32 × 1613 × 64 B 为镜像。主结果 32 × 256 B 预填 0xff，预热结果另分配。请求按通道连续，数量 32 × count，reserved 全零，数据、源区和保护区按 issue32 全量初始化并留存快照。
2. 独立 ablation_warm(comm, output, workers=1)，两个 GM 指针加一个 uint32，blockDim=1。调用 SDMAPrewarmSqPages 预热全部 32 通道，同流同步后通过 rr32::CheckSamples(samples,1,true,span) 和 rr32::CheckWarm，工作区逐字节不变。
3. 仅 A3、M2 启动 ablation_prepare(workspace, scratch, requests, mode)，三个 GM 指针加一个 uint32，按 8 B 对齐共 32 B，blockDim=32。立即同流同步，逐字节确认工作区与请求不变。复制完整 scratch 到主机，必须通过 issue32::CheckPrep(config, mode, before, snapshot, arenaBytes, scratch设备地址, 主机请求快照, 请求条数, requests设备地址)。校验所有绑定及 M2 全部 51,616 条 SQE。A3 只核对票据与队列，不通过主机读取实际 SQ。其余模式跳过准备核。全程禁止改动请求、工作区、镜像或重新分配缓冲。未通过时不得发主核。
4. ablation_main(workspace, scratch, requests, output, workers, size=512, sqes, count, diag, mode)，4 个 GM 指针和 6 个 uint32，共 56 B，最后 4 B 必须显式填 mode，blockDim=workers。同流同步后通过原 issue32::Check(config, rows, before, after, summary)，检查未使用结果槽全 0xff、完整 payload、guard、源数据、请求、CommArgs、非活动队列和 scratch 后缀不变（从 scratchBytes 到 arenaBytes）。检查安全清理和退出码。任何失败立即停并保存现场，超时或锁未释放不复用队列。
5. 每通道单笔头尾增量为 2，数据和标记各一次门铃。批量每通道 12 个满批和末批 76 数据加 1 完成，增量 1613，按原深度取模。8 AIV 时每核按圈轮转 4 条独立通道，每通道双槽，等最老整圈后再复用。软件窗口不代表硬件瞬时并行度。

## 时间与判读

关闭诊断为主基线。首圈取 max(firstEnd) − min(start)，端到端取 max(end) − min(start)。单核均值取各核局部区间平均。批量每包取各核无等待下发区间总和除以 51,200，Mpps 取有效数据笔数除以共同端到端微秒。每批下发、轮询和额外标记分别统计。开启诊断只用于定位和配对扰动。

- B0 已经用 MTE3 写 SQ。AtomicCas、通道回写及清理在计时区间外。A2 保留 S→MTE3、MTE3→S、DSB、PIPE_ALL 及门铃后的 MTE3→MTE2 依赖。没有证据允许删去这些保护，不能据此声称找到硬件最小屏障集。检查反汇编，若编译器已将 B0 等价特化，按无可分辨差异报告。
- A3 的准备核使用标量构造、DCCI、PIPE_ALL 和 DSB，主核在计时前准备 tail。首圈只覆盖门铃软件发布，含各核起步差，不能证明硬件接收或生效时刻。控制门铃及等待计入端到端。A3 不参与完整下发达标判定。
- M2 的 build 列包含 GM 镜像装载及同步，跳过请求读取与构建。差值是预构替代后的净收益，仍受镜像搬运、回收与排队影响。A1/M1 的 UB 初始化发生在主核计时前。所有模式另报预热事件、准备事件、主核事件和完整首用时间，不把移出计时区间的工作算作消失。
- 旧版曾丢失首行计时字段，保留逐字段 volatile 发布、首行清理与 MTE2 回读。拒绝无效时间。两对样本只报中位和范围，不作高分位或硬件饱和判断。

## 离线汇总和本地复核

仅在全部校验通过后导出活动核的连续 Result 到 m{mode}-w{workers}-b512-s{sqes}-n{count}-d{diag}-r{rep}.bin，rep 从 1 开始。使用 python3 -B summarize.py 目录 --ns-per-tick 实测值 --repeats 2。输出 JSON 的 off/on 各列为 [中位,最小,最大]，wave、e2e 和 core_*_us 单位 µs，per_data、per_sqe 单位 ns，issueSpans 和 wait 单位 ns/批，ratio8to32 为包率比。原始成对值保留在 pairs。对照每个批量模式的 32 核包率与 50 Mpps 及同版基线，并列出 8/32 比值。

从工作树根目录执行以下本地检查。主机模型验证描述符、回绕、代次、窗口、票据和计时分段，不模拟设备时序，不能替代上机全量验数。

```bash
set -eu
b=tests/sdma/benchmark/issue32_ablation
out=$(mktemp -d)
for flags in "-std=c++14 -O1 -g -no-pie -fsanitize=address,undefined -fno-omit-frame-pointer -fno-sanitize-recover=all" "-std=c++17 -O2"; do
  g++ $flags -Wall -Wextra -Werror -Itests/sdma/unit/batch_stubs -Iinclude "$b/test.cpp" -o "$out/test"
  ISSUE32_MODEL_DIR="$out" "$out/test"
  python3 -B "$b/test_report.py" "$out"
done
```
