# TileXR 离线带宽标定工具（`tilexr_bw_calibrate`）

本工具用于对目标 Ascend A5 机型执行策略 2（`GRANULARITY_ONLY` 小包自限速）离线扫描标定，采集每个对齐切片档位的实测带宽分布与端到端算子耗时，并与同场景策略 3（`HYBRID_PACED`）耗时对照，导出可直接供 `TileXR::CoreBwPlan::SelectConfigWithCalibrationGB` 使用的 `BwGranularityEntry` 标定表。

## 覆盖维度

| 维度 | 扫描范围 |
| :--- | :--- |
| 搬运主体 | `AIC`、`AIV` |
| 方向 | `READ`、`WRITE` |
| 介质 | `HBM`、`L2`、`P2P`（双卡以上自动探测） |
| 并发方式 | `SINGLE_CORE`、`ONE_C_ONE_V`、`ONE_C_TWO_V`、`FULL_CHIP` |
| 搬运模式 | `CONTIGUOUS`、`STRIDED`、`ND2NZ`（AIC 读） |
| 切片大小 | 默认扫描 `512 / 1024 / 2048 / 4096 / 8192 / 16384 / 32768 B`（支持 `--slices` 自定义） |
| 统计指标 | 带宽中位数（`medianGBps`）、波动上下分位（`p05GBps` / `p95GBps`）、并发总吞吐（`totalThroughputGBps`）、策略 2 耗时（`kernelLatencyUs`）与策略 3 对照耗时（`pacedKernelLatencyUs`） |

## 构建

在安装 CANN 与 `bisheng` 的 A5 主机上执行：

```bash
source "${ASCEND_HOME_PATH}/set_env.sh"
cmake -S tools/bw_calibration -B build/bw_calibration
cmake --build build/bw_calibration -j
```

## 运行示例

```bash
# 快速冒烟（覆盖全部 7 个维度，约数秒完成）
./build/bw_calibration/tilexr_bw_calibrate \
    --kernel ./build/bw_calibration/bw_calibration_kernel.o \
    --quick \
    --out-csv calib_quick.csv \
    --out-header calib_table_generated.h

# 全量离线标定并导出 C++14 标定表头文件
./build/bw_calibration/tilexr_bw_calibrate \
    --kernel ./build/bw_calibration/bw_calibration_kernel.o \
    --iters 9 --warmup 2 --window-us 250 --fixed-bytes 4194304 \
    --out-csv calib_full.csv \
    --out-header calib_table_generated.h
```

导出的 `calib_table_generated.h` 包含 `TileXR::BW_CALIB_TABLE` 与 `TileXR::BW_CALIB_TABLE_COUNT`，可直接传入：

```cpp
TileXR::BwLimiterConfig cfg = TileXR::CoreBwPlan::SelectConfigWithCalibrationGB(
    50.0f, 0.05f, scenario, TileXR::BW_CALIB_TABLE, TileXR::BW_CALIB_TABLE_COUNT);
```
