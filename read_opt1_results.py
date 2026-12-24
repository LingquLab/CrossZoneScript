#!/usr/bin/env python3
"""Read-only parser for saved /mnt/sfsturbo/tilexr/workspaces/admin/runs/t9_opt1 results & profile."""

import argparse
import json
import re
import subprocess
import sys

KEY = r"C:\Users\z00813871\.ssh\public_huabei3_fp8.pem"
ENTRY_HOST = "root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com"
ENTRY_PORT = "31586"

REMOTE_PARSE = r'''#!/usr/bin/env python3
import json
from pathlib import Path
import statistics
import sys

OPT_REPO = Path("/mnt/sfsturbo/tilexr/workspaces/admin/repos/tilexr_t9_opt1")
RUN_DIR = Path("/mnt/sfsturbo/tilexr/workspaces/admin/runs/t9_opt1")
DATA_BYTES = 8192 * 6 * 7168 * 2

for spath in (
    str(OPT_REPO / "tests" / "moonep_combine_ht"),
    str(OPT_REPO / "tests" / "moonep_combine_ht" / "perf_suite" / "common"),
    str(OPT_REPO / "tools" / "profiling" / "python"),
):
    if spath not in sys.path:
        sys.path.insert(0, spath)

from profile_trace import timing_cycles, INTER, INTER_SHIFT, PAYLOAD_BITS, INTER_EVENT_NAMES
from tilexr_profiling.budgets import InputBudget, InputLimits
from tilexr_profiling.records import load_record_files

results = []
batch_errors = {}

for bname in ("qp_16_16", "qp_32_16", "qp_48_16", "qp_24_8"):
    bdir = RUN_DIR / bname
    cfg_path = bdir / "batch_cfg.json"
    if not cfg_path.is_file():
        batch_errors[bname] = "missing_cfg"
        continue
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cases = cfg["cases"]
    iters = cfg["iters"]
    warmup = 5
    parsed = {cs["id"]: {r: {} for r in range(64)} for cs in cases}
    for r in range(64):
        logp = bdir / f"rank-{r}" / "stdout.log"
        if not logp.is_file():
            continue
        for line in logp.read_text(errors="replace").splitlines():
            if not line.startswith("world=64 "):
                continue
            kv = {}
            for tok in line.split():
                if "=" in tok:
                    k, v = tok.split("=", 1)
                    kv[k] = v
            cid = kv.get("case_id")
            if cid in parsed and kv.get("correctness") == "pass":
                parsed[cid][r][int(kv["round"])] = float(kv["acl_us"])
    for cs in cases:
        cid = cs["id"]
        acl_slowest, cyc_slowest = [], []
        for rd in range(warmup, iters):
            acls = [parsed[cid][r].get(rd) for r in range(64)]
            if any(x is None for x in acls):
                continue
            cycs = []
            ok = True
            for r in range(64):
                rec = bdir / cid / f"rank-{r}" / f"capture.rank{r}.round{rd}.records"
                if not rec.is_file():
                    ok = False
                    break
                cycs.append(timing_cycles(rec, r, cs["launch_blocks"]))
            if ok:
                acl_slowest.append(max(acls))
                cyc_slowest.append(max(cycs))
        if not acl_slowest:
            batch_errors[cid] = "no_valid_rounds"
            continue
        med_acl = statistics.median(acl_slowest)
        med_cyc = statistics.median(cyc_slowest)
        ratio = med_cyc / med_acl if med_acl > 0 else 0.0
        cpu_mhz = 1000.0 if 500.0 <= ratio <= 1500.0 else 50.0
        med_op_us = med_cyc / cpu_mhz
        min_op_us = min(cyc_slowest) / cpu_mhz
        results.append({
            "id": cid, "batch": bname, "ded": cs["ded"],
            "intra": cs["intra"], "inter": cs["inter"], "reducers": cs["reducers"], "final": cs["final"],
            "ps": cs["ps"], "p0": cs["p0"], "p1": cs["p1"], "chunk": cs["chunk"], "splits": cs["splits"],
            "visit": cs["visit"], "order_kind": cs.get("order_kind", ""),
            "valid_rounds": len(acl_slowest),
            "med_op_us": round(med_op_us, 2),
            "min_op_us": round(min_op_us, 2),
            "med_acl_us": round(med_acl, 2),
            "bw_op_GBs": round(DATA_BYTES / (med_op_us * 1000.0), 2),
            "bw_acl_GBs": round(DATA_BYTES / (med_acl * 1000.0), 2),
            "cycles_per_us": cpu_mhz,
        })

results.sort(key=lambda x: x["med_op_us"])

def parse_profile(pdir):
    cfgp = pdir / "cfg.json"
    if not cfgp.is_file():
        return None
    cfg = json.loads(cfgp.read_text(encoding="utf-8"))
    cs = cfg["cs"]
    r0_log = (pdir / "rank-0" / "stdout.log").read_text(errors="replace") if (pdir / "rank-0" / "stdout.log").is_file() else ""
    verify_all = ("row_check=all" in r0_log and "correctness=pass" in r0_log)
    rec = pdir / "rank-0" / "capture.rank0.round3.records"
    if not rec.is_file():
        return {"case": cs["id"], "verify_all": verify_all, "error": "records_missing"}
    limits = InputLimits(max_bytes_per_file=256 * 1024 * 1024, max_total_bytes=512 * 1024 * 1024, max_records=50_000_000)
    rec_files = load_record_files([rec], InputBudget(limits))
    rf = rec_files[0]
    streams = {}
    for st in rf.streams:
        streams[st.stream_id] = [(int(r.event_id), int(r.timestamp)) for r in st.records]
    all_ts = [t for recs in streams.values() for _, t in recs]
    if not all_ts:
        return {"case": cs["id"], "verify_all": verify_all, "error": "empty"}
    t0 = min(all_ts)
    cpu_mhz = 1000.0
    intra_n, inter_n, red_n = cs["intra"], cs["inter"], cs["reducers"]
    # Role end spans
    def role_span(lo, hi):
        ends = [(max(t for _, t in streams[i]) - t0) / cpu_mhz for i in range(lo, hi) if streams.get(i)]
        starts = [(min(t for _, t in streams[i]) - t0) / cpu_mhz for i in range(lo, hi) if streams.get(i)]
        if not ends:
            return {}
        return {"cnt": len(ends), "min_start": round(min(starts), 1), "med_end": round(statistics.median(ends), 1), "max_end": round(max(ends), 1)}

    inter_detail = {}
    for lane in (intra_n, intra_n + inter_n - 1):
        recs = streams.get(lane, [])
        ev = {}
        pairs = {}
        active = {}
        last_flush_end = None
        gap_prep = 0.0
        gap_cnt = 0
        cqe_cnt = 0
        for eid, cyc in recs:
            tag = eid >> PAYLOAD_BITS
            if tag == INTER and (eid & (1 << 27)):
                kind = (eid >> INTER_SHIFT) & 31
                name = INTER_EVENT_NAMES[kind] if kind < len(INTER_EVENT_NAMES) else f"k{kind}"
                us = (cyc - t0) / cpu_mhz
                d = ev.setdefault(name, {"cnt": 0, "first": us, "last": us})
                d["cnt"] += 1
                if us < d["first"]: d["first"] = us
                if us > d["last"]: d["last"] = us
                if name == "inter_cqe":
                    cqe_cnt += 1
                if name.endswith("_begin"):
                    base = name[:-6]
                    if name == "inter_flush_begin" and last_flush_end is not None:
                        gap_prep += (us - last_flush_end)
                        gap_cnt += 1
                    active[base] = us
                elif name.endswith("_end"):
                    base = name[:-4]
                    if base in active:
                        pairs[base] = pairs.get(base, 0.0) + (us - active.pop(base))
                    if name == "inter_flush_end":
                        last_flush_end = us
        inter_detail[f"lane{lane}"] = {
            "start": round(ev.get("inter_send_begin", {}).get("first", -1), 1),
            "first_wait": round(ev.get("inter_gateway_wait_begin", {}).get("first", -1), 1),
            "first_flush": round(ev.get("inter_flush_begin", {}).get("first", -1), 1),
            "end": round(ev.get("inter_send_end", {}).get("last", -1), 1),
            "flushes": ev.get("inter_flush_begin", {}).get("cnt", 0),
            "cqes": cqe_cnt,
            "pairs_us": {k: round(v, 1) for k, v in pairs.items()},
            "prep_gaps_us": round(gap_prep, 1),
            "prep_gaps_cnt": gap_cnt,
        }
    return {
        "case": cs["id"],
        "verify_all": verify_all,
        "r0_span_us": round((max(all_ts) - t0) / cpu_mhz, 1),
        "roles": {
            "intra": role_span(0, intra_n),
            "inter": role_span(intra_n, intra_n + inter_n),
            "gw_reduce": role_span(intra_n + inter_n, intra_n + inter_n + red_n),
            "final": role_span(intra_n + inter_n + red_n, cs["launch_blocks"]) if cs["ded"] else {},
        },
        "inter_detail": inter_detail,
    }

profiles = {}
for pname in ("profile_best_ded64", "profile_best_reuse64"):
    pdir = RUN_DIR / pname
    if pdir.is_dir():
        profiles[pname] = parse_profile(pdir)

print("PARSE_JSON_BEGIN")
print(json.dumps({"results": results, "batch_errors": batch_errors, "profiles": profiles}, ensure_ascii=False))
print("PARSE_JSON_END")
'''


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", default=None)
    parser.parse_known_args()
    ssh = [
        "ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null", "-o", "ConnectTimeout=20",
        "-p", ENTRY_PORT, "-i", KEY, ENTRY_HOST, "python3 -"
    ]
    p = subprocess.run(ssh, input=REMOTE_PARSE.replace("\r\n", "\n").encode("utf-8"), capture_output=True, timeout=180)
    out = p.stdout.decode("utf-8", errors="replace").replace("\r\n", "\n")
    err = p.stderr.decode("utf-8", errors="replace").replace("\r\n", "\n")
    m = re.search(r"PARSE_JSON_BEGIN\s*(\{.*?\})\s*PARSE_JSON_END", out, re.S)
    if m:
        print(json.dumps(json.loads(m.group(1)), indent=2, ensure_ascii=False))
        sys.exit(0)
    sys.stderr.write(f"rc={p.returncode}\nSTDOUT:\n{out[-1500:]}\nSTDERR:\n{err[-1500:]}\n")
    sys.exit(1)


if __name__ == "__main__":
    main()
