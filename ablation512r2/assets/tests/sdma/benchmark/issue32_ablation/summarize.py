"""仅对已通过主机全量校验且具有同版基线的完整配对做比较。"""
import argparse
import importlib.util
import json
import math
from pathlib import Path
from statistics import median

spec = importlib.util.spec_from_file_location("issue32_report", Path(__file__).resolve().parent.parent / "issue32/report.py")
base = importlib.util.module_from_spec(spec)
spec.loader.exec_module(base)
names = ("B0", "A1", "A2", "A3", "B0_batch", "M1", "M2")


def cases():
    for mode in range(7):
        for workers in ((32,) if mode < 4 else (8, 32)):
            yield mode, (workers, 512, 1, 1) if mode < 4 else (workers, 512, 128, 1600)


def sample(path, cfg, mode, diag, ns):
    stats = base.load(path, cfg, diag, ns)
    rows = [dict(zip(base.FIELDS, row)) for row in base.RECORD.iter_unpack(path.read_bytes())]
    if mode == 3 and any(r["build"] or r["sqWrite"] or r["barriers"] for r in rows):
        raise ValueError(f"{path}: A3 仅允许门铃分段")
    stats.update(core_issue_us=ns * sum(r["issueSpans"] for r in rows) / cfg[0] / 1000,
                 core_first_us=ns * sum(r["firstEnd"] - r["start"] for r in rows) / cfg[0] / 1000,
                 core_e2e_us=ns * sum(r["end"] - r["start"] for r in rows) / cfg[0] / 1000,
                 mpps=32 * cfg[-1] / stats["e2e"])
    return stats


def summarize(root, ns, repeats):
    if repeats < 2 or not math.isfinite(ns) or ns <= 0:
        raise ValueError("需要实测正数 ns/tick 和至少两对样本")
    out = {}
    for mode, cfg in cases():
        w, size, batch, count = cfg
        key = f"{names[mode]}/{w}"
        prefix = f"m{mode}-w{w}-b{size}-s{batch}-n{count}"
        pairs = [[sample(root / f"{prefix}-d{d}-r{i}.bin", cfg, mode, d, ns)
                  for d in (0, 1)] for i in range(1, repeats + 1)]
        def aggregate(d):
            result = {}
            for k in pairs[0][d]:
                values = [p[d][k] for p in pairs]
                result[k] = [median(values), min(values), max(values)]
            return result
        off = aggregate(0)
        out[key] = dict(off=off, on=aggregate(1), pairs=pairs,
                        perturb_pct={k: median(100 * (b[k] / a[k] - 1) for a, b in pairs)
                                     for k in ("wave", "issueSpans", "e2e")})
        ref = out[f"{'B0' if mode < 4 else 'B0_batch'}/{w}"]["off"]
        out[key]["vs_baseline_pct"] = {k: 100 * (off[k][0] / ref[k][0] - 1)
                                       for k in ("wave", "per_data", "e2e", "mpps")}
    ratios = {m: out[m + "/8"]["off"]["mpps"][0] / out[m + "/32"]["off"]["mpps"][0]
              for m in names[4:]}
    return dict(ns_per_tick=ns, repeats=repeats, runs=out, ratio8to32=ratios)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--ns-per-tick", type=float, required=True)
    parser.add_argument("--repeats", type=int, default=2)
    args = parser.parse_args()
    print(json.dumps(summarize(args.root, args.ns_per_tick, args.repeats), indent=2, allow_nan=False))
