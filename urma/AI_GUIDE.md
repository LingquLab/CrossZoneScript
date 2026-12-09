# AI接手说明

先读 `HANDOFF.md`、`BATCH_EXECUTION.md`、`DEPLOYMENT.json`、`cluster.json` 和 `controller/nightly_cases.json`。主控只在node0执行。没有这段聊天或HAPI也能运行；CANN、驱动与SSH认证是机器已有基础。

## 定位与证据

1. `./status.sh` 读取当前run_id和失败数，不启动测试。查看对应 `state/all-nightly-<run_id>/summary.json`、`failures.json`、两套summary.json内的attempts及已有attempts.jsonl和控制日志。
2. 在失败项的POD目录读取rank日志、result.json和字节账本，区分构造/校验错误、超时与公共环境错误。不能只凭退出码或缺少PASS标记推断根因。
3. `./check.sh` 只做CPU环境与清单检查。NPU空闲以实际启动前进程查询为准；源码与产物的散列在DEPLOYMENT.json。

## 修改范围

Dispatch源码在 `suites/589a3af5ca92/source/tools/urma_coalesce_bench/`；burst在 `suites/a54e016c952a/source/tools/urma_coalesce_bench/`。优先修改测试Host、kernel、用例构造和校验。不要改正式算子API、系统通信库或系统依赖来迁就测试，不要删校验以取得通过。测试目录SDK中已获批准的两处未使用符号可选加载改动见SDK_COMPATIBILITY.json；保留该补丁及备份，不得自行扩大到其他接口。控制脚本在controller，修改它们时也需同步版本、检查点和散列约束。

运行中不要替换二进制。先用stop.sh并查看清理记录。`nightly-suite.active.json` 存在时重建/同步会拒绝执行，包括异常中断后的待清理状态；不能直接删除锁来绕过清理。先按原部署续跑恢复清理或调查本任务遗留进程，只能清理匹配本任务的标签与路径。

保留修改前文件或diff。主节点各套原始source.tar来自固定Git提交，可用于提取对比；SDK和所需第三方头文件已在本地，不需要重新拉仓库。默认重建只编译测试程序，复用本地SDK：

```bash
./rebuild.sh dispatch
./deploy.sh dispatch
./check.sh
```

这三步不运行NPU。重建失败时看logs下的编译日志；同步失败时保留NEEDS_SYNC.json并修复后重做deploy。新deployment_id包含实际源码、产物和控制脚本指纹，报告基线提交与本地修改部署标识，不能把本地修改冒充基线通过。

## 实测

用户明确允许占用NPU后才运行 `./run.sh`。需要调查可用 `--foreground`；已有同部署运行中断时用 `--resume-run-id`。修改产物后必须新建运行，不继承旧部署的PASS。普通单例错误记录后继续，公共环境错误停止；不得无限重试、修改系统PAM/SSH/CANN配置、重置设备或杀其他任务。

只改控制脚本而不改测量内容时，可在pod_run_all_nightly.py的参数JSON中显式提供adopt_control_deployment（旧部署ID）及resume_run_id（旧主运行ID），并使用唯一的新run_id。先核对没有NEEDS_SYNC和活动控制器，旧运行八节点清理均为PASS且owned_remaining为0。控制器会检查deployments下两份清单的源码、SDK及二进制散列相同，并检查完整计划和测量参数相同；不满足就停止，不得放宽断言。采用的旧PASS保留原测量部署、运行和日志路径，以cases_carried单独报告；它们不是新控制脚本的实测结果。被占用保护中断的整批保持PENDING，不因日志里出现PASS而自行改判。

报告必须指出实际完成的用例数、配置、部署ID、日志位置以及未验证部分。CPU构建和模拟检查不能代替实际32P/64P验证。

批量调度入口为controller/pod_run_grouped_nightly.py，原生批量循环复用初始化。remote_dispatch_control.py只负责有界启动、占用保护、清理与释放后的harvest，nightly_records.py统一写检查点和CSV。不能因整批缺少结束标记而丢掉此前已在所有rank完成的有效前缀，也不能把部分rank的PASS当成全体通过。270秒批次超时后的未完成项保持PENDING；公共错误停止而非无限重建。收集前必须八节点清理确认，不在NPU运行期间反复完整解析日志。
