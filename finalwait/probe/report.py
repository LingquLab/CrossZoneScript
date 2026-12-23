#!/usr/bin/env python3
"""按配对运行生成中文下发时延表。只读取运行器全量校验通过后导出的 Result。"""
import argparse
import math
import struct
from pathlib import Path
from statistics import median

FIELDS = """start firstEnd lastIssue end issueSpans wait markerSpans fullSpans
build sqWrite barriers doorbell firstBell minBell maxBell fullSubmit
worker status posted retired payloads measuredSqes fullPosts peak
mainWorkers size sqes count diag fullMeasured firstBuildStart lastBellEnd""".split()
RECORD = struct.Struct("<32Q")


def cases(full=False):
    if full:
        for w in (1, 4, 8, 16, 32):
            for size in (512, 1024):
                for batch in (1, 16, 32, 64, 128):
                    for count in (max(batch - 1, 1), 1600):
                        yield w, size, batch, count
        return
    for w in (1, 4, 8, 16, 32):
        yield w, 512, 1, 1
        yield w, 512, 128, 1600
    for batch in (1, 16, 32, 64):
        yield 32, 512, batch, 1600
    yield 32, 1024, 128, 1600


def load(path, cfg, diag, ns, window=2):
    w, size, batch, count = cfg
    data = path.read_bytes()
    if len(data) != RECORD.size * w:
        raise ValueError(f"{path}: 结果长度错误")
    rows = [dict(zip(FIELDS, row)) for row in RECORD.iter_unpack(data)]
    width = 32 // w
    capacity = max(batch - 1, 1)
    rounds = (count + capacity - 1) // capacity
    per_worker = rounds * width
    parts = ("build", "sqWrite", "barriers", "doorbell")
    for i, r in enumerate(rows):
        expected = dict(worker=i, mainWorkers=w, size=size, count=count, diag=diag,
                        sqes=batch, status=0, posted=per_worker, retired=per_worker,
                        payloads=count * width, peak=min(rounds, window) * width,
                        measuredSqes=width * (count + (rounds if batch > 1 else 0)),
                        fullPosts=width * (count // capacity),
                        fullMeasured=width * (count // capacity) * batch)
        if any(r[k] != v for k, v in expected.items()):
            raise ValueError(f"{path}: 核 {i} 参数、状态或计数错误")
        total = sum(r[k] for k in parts)
        if diag:
            if not (r["start"] <= r["firstBuildStart"] < r["lastBellEnd"] <= r["lastIssue"]
                    and r["minBell"] <= r["firstBell"] <= r["maxBell"]
                    and r["minBell"] * per_worker <= r["doorbell"] <= r["maxBell"] * per_worker
                    and r["fullSubmit"] <= min(total, r["fullSpans"])):
                raise ValueError(f"{path}: 核 {i} 诊断计时不一致")
        elif any(r[k] for k in ("firstBuildStart", "lastBellEnd", "minBell", "maxBell",
                                 "firstBell", "fullSubmit")):
            raise ValueError(f"{path}: 核 {i} 关闭打点时出现诊断记录")
        if not (0 < r["start"] < r["firstEnd"] <= r["lastIssue"] < r["end"]
                and bool(total) == bool(diag) and total <= r["issueSpans"]
                and 0 < r["fullSpans"] <= r["issueSpans"] and r["wait"] > 0
                and bool(r["markerSpans"]) == (batch == 1)
                and r["issueSpans"] + r["wait"] + r["markerSpans"] <= r["end"] - r["start"]):
            raise ValueError(f"{path}: 核 {i} 时间戳或分段不一致")

    def summed(k):
        return sum(r[k] for r in rows)

    def wall(k):
        return (max(r[k] for r in rows) - min(r["start"] for r in rows)) * ns / 1000

    # 纳秒/通道批次。跨核求和仅用于加权均值。
    scale = ns / summed("posted")
    stats = {k: summed(k) * scale for k in parts + ("issueSpans", "wait", "markerSpans")}
    stats.update(wave=wall("firstEnd"), e2e=wall("end"),
                 per_sqe=summed("issueSpans") * ns / summed("measuredSqes"),
                 per_data=summed("issueSpans") * ns / summed("payloads"),
                 full=summed("fullSpans") * ns / summed("fullPosts"),
                 total=sum(stats[k] for k in parts),
                 total_sq=sum(summed(k) for k in parts) * ns / summed("measuredSqes"),
                 total_data=sum(summed(k) for k in parts) * ns / summed("payloads"),
                 first_db=summed("firstBell") * ns / w,
                 min_db=min(r["minBell"] for r in rows) * ns,
                 max_db=max(r["maxBell"] for r in rows) * ns,
                 db_sum=summed("doorbell") * ns / 1000,
                 residual=(summed("end") - summed("start") - summed("wait") -
                           summed("markerSpans") - summed("issueSpans")) * scale)
    return stats


def report(root, ns, repeats, full=False):
    if not math.isfinite(ns) or ns <= 0 or repeats < 2:
        raise ValueError("必须提供实测正数 ns/tick，且每种配置至少两对")
    grouped = {}
    for cfg in cases(full):
        w, size, batch, count = cfg
        name = f"w{w}-b{size}-s{batch}-n{count}"
        pairs = []
        for rep in range(1, repeats + 1):
            off, on = [load(root / f"{name}-d{d}-r{rep}.bin", cfg, d, ns) for d in (0, 1)]
            pairs.append((off, on))
        base, trace = [{k: median(p[d][k] for p in pairs) for k in pairs[0][d]} for d in (0, 1)]
        perturb = {k: median(100 * (b[k] / a[k] - 1) for a, b in pairs)
                   for k in ("wave", "issueSpans", "e2e")}
        waves = [p[0]["wave"] for p in pairs]
        grouped[cfg] = base, trace, perturb, min(waves), max(waves)

    text = ["### D2D 纯下发与端到端实测", "",
            f"31537，32 通道，按 {ns:.9f} ns/tick 换算，每配置 {repeats} 对，取各轮中位数。"
            "配置依次为 AIV 数、包长 B、每批 SQE 数和每通道数据笔数。", "",
            "#### 每通道只发 1 条 512 B 数据 SQE，全 32 通道下发时间", "",
            "下列区间来自关闭分段打点的各轮共同耗时，额外完成标记单列。", ""]
    for w in (1, 4, 8, 16, 32):
        a, _, _, low, high = grouped[w, 512, 1, 1]
        verdict = "各轮均不超过 3 µs" if high <= 3 else (
            "各轮均超过 3 µs" if low > 3 else "各轮跨越 3 µs")
        text.append(f"- {w} AIV：{a['wave']:.4f} µs [{low:.4f}, {high:.4f}]，{verdict}")
    text += ["", "#### 关闭分段打点的基线", "",
            "首轮和端到端均为全核共同时间。下发列按核内无等待区间加权，含轮转循环。"
            "单批指一条通道的一次提交。单条模式额外完成标记的下发另列。", "",
            "| 配置 | 首轮 32 通道 µs [范围] | 端到端 µs | 下发 µs/批 | 满批 µs/批 | ns/SQE | ns/数据包 | 轮询 µs/批 | 额外标记 µs/批 | 其他 ns/批 |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for cfg, (a, _, _, low, high) in grouped.items():
        name = "/".join(map(str, cfg))
        text.append(f"| {name} | {a['wave']:.4f} [{low:.4f}, {high:.4f}] | {a['e2e']:.4f} | "
                    f"{a['issueSpans']/1000:.5f} | {a['full']/1000:.5f} | {a['per_sqe']:.3f} | "
                    f"{a['per_data']:.3f} | {a['wait']/1000:.5f} | {a['markerSpans']/1000:.5f} | {a['residual']:.3f} |")
    text += ["", "#### 开启分段打点的诊断数据", "",
             "前五个耗时列为每通道批次的加权平均，单位 ns。门铃累计为所有核耗时之和，不能当作并行墙钟。"
             "扰动为同轮开启相对关闭的变化百分比，再对各对取中位数。", "",
             "| 配置 | 构建 | 写 SQ | 缓存与屏障 | 门铃 | 纯下发合计 | ns/SQE | ns/数据包 | 首次门铃均值 ns | 单次门铃最小/最大 ns | 门铃累计 µs | 轮询 µs/批 | 端到端 µs | 首轮/下发/端到端扰动 % |",
             "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for cfg, (_, b, delta, _, _) in grouped.items():
        name = "/".join(map(str, cfg))
        cols = " | ".join(f"{b[k]:.3f}" for k in ("build", "sqWrite", "barriers", "doorbell",
                                                   "total", "total_sq", "total_data", "first_db"))
        change = "/".join(f"{delta[k]:+.2f}" for k in ("wave", "issueSpans", "e2e"))
        text.append(f"| {name} | {cols} | {b['min_db']:.3f}/{b['max_db']:.3f} | {b['db_sum']:.4f} | "
                    f"{b['wait']/1000:.5f} | {b['e2e']:.4f} | {change} |")
    text += ["", "#### 512 B 到 1 KiB 的变化（32 核，每批 128 条）", ""]
    small, large = (grouped[32, size, 128, 1600][0] for size in (512, 1024))
    for key, label in (("issueSpans", "每批下发"), ("wait", "每批轮询"), ("e2e", "端到端")):
        text.append(f"- {label}变化 {100*(large[key]/small[key]-1):+.2f}%")
    return "\n".join(text)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--ns-per-tick", type=float, required=True)
    parser.add_argument("--repeats", type=int, default=2)
    parser.add_argument("--full", action="store_true", help="仅在已具备完整 100 组数据时使用")
    args = parser.parse_args()
    print(report(args.root, args.ns_per_tick, args.repeats, args.full))
