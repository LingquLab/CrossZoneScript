# PR22 八机部署与 timer 对比

本会话已获授权使用 PR #22，固定提交为 `184bb5a6e97669dfd5ad702a49f355cf7888bfbb`。
目标服务器为 `141.61.94.99/.103/.107/.111/.139/.143/.147/.151`，均使用现有容器 `deepep_test_zzy`。
绿区 PC 克隆到 `D:\cross_zone\DeepGEMM-Ascend-public`，服务器宿主和容器内的代码路径均为 `/home/c00996840/ai/DeepGEMM-Ascend-public`。

1. `preflight.py`：只读检查实际容器挂载、ABI 和目标卡 0–7 的进程占用。检查不可识别时不判为空闲。
2. 确认已有目录无冲突后，准备固定提交和匹配 native 扩展，不覆盖其他任务的修改。
3. 正式测试沿用 `scripts/pull_and_run_megamoe_ep64.sh`，两组仅切换 `--timer 0/1`，都显式开启 `--measure-timer`，保留默认算法和同步配置。
4. 使用固定 shape 和全部原始样本，报告最慢 rank 的中位数、P95、min/max 及 timer 差值；同时记录端到端耗时，区分构建、trace 导出和 kernel 耗时。
5. 只清理本轮创建的 worker；不重置设备、不停止他人任务、不复制绿区 PC 私钥到服务器。

尚未完成部署或性能测试。发现缺失容器、依赖或不可识别占用时，先定位具体缺失条件。
