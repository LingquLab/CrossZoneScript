#!/usr/bin/env python3
"""Read-only diff between 20261224_102348_16p_32p_bw (319.68 GB/s) and 20261224_122806_p2p_fanout_bw (172.49 GB/s)."""
import json, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import modelarts_workers as mw


def main():
    job_text = (HERE / "job_page.txt").read_text(encoding="utf-8")
    parsed = mw.parse_job_text(job_text)
    key_file = mw.resolve_key_file(parsed, None, None)
    ssh_bin = mw.find_openssh_tool("ssh") or "ssh"

    remote_py = r"""
import glob, json, os

def inspect(label, res_glob, log_glob):
    ps = sorted(glob.glob(res_glob))
    out = {"label": label, "found": len(ps)}
    if ps:
        d = json.load(open(ps[0]))
        out["file"] = ps[0]
        out["world"] = d.get("world")
        out["bw"] = d.get("bandwidth_gb_s_per_rank")
        out["slow_us"] = d.get("slowest_rank_us")
        out["prof"] = d.get("profile_breakdown_us")
        out["completion"] = d.get("completion")
        out["doorbells"] = d.get("doorbells")
        out["max_sq_bb"] = d.get("max_sq_bb_per_qp")
        out["max_cqes"] = d.get("max_cqes_per_qp")
        out["slots"] = d.get("source_slots_min_rank")
        out["payload"] = d.get("payload_bytes")
        r0 = (d.get("rounds") or [{}])[2] if len(d.get("rounds") or []) > 2 else (d.get("rounds") or [{}])[0]
        out["rank_us_sample"] = [round(x, 2) for x in (r0.get("rank_us") or [])]
        rl = (d.get("rank_ledger") or [{}])[0]
        out["ledger0"] = {k: rl.get(k) for k in ("clos_six_bytes", "clos_two_bytes", "sq_depth", "cq_depth", "active_qps", "max_sq_bb", "max_cqes")}
    ls = sorted(glob.glob(log_glob))
    if ls:
        lines = [ln.strip() for ln in open(ls[0], errors="replace") if any(k in ln for k in ("CreateSharedQueues", "ImportSharedQueues", "IPC", "TileXRCommInit", "URMA_TRAFFIC", "URMA_COMPLETION", "shared QP"))]
        out["log_head"] = lines[:12]
    return out

base = "/mnt/sfsturbo/tilexr/workspaces/d00943142/runs"
a = inspect("fast_1023_5928q",
    f"{base}/20261224_102348_16p_32p_bw/nodes/worker-0/results/16p_dual_pod/*row131072*clos_only*/result.json",
    f"{base}/20261224_102348_16p_32p_bw/nodes/worker-0/results/16p_dual_pod/batches/qp16_8/rank0.log")
b = inspect("slow_1228_ktx68",
    f"{base}/20261224_122806_p2p_fanout_bw/nodes/worker-0/results/dp_st1/*row131072*flat64_tailcqe*clos_only*/result.json",
    f"{base}/20261224_122806_p2p_fanout_bw/nodes/worker-0/results/dp_st1/batches/qp16_8/rank0.log")
c = inspect("slow_1228_p2p2_split",
    f"{base}/20261224_122806_p2p_fanout_bw/nodes/worker-0/results/dp_st1/*row131072*p2p2_split_tailcqe*clos_only*/result.json",
    f"{base}/20261224_122806_p2p_fanout_bw/nodes/worker-0/results/dp_st1/batches/qp16_8/rank0.log")
ri = json.load(open("/etc/hccl_rootinfo.json"))
r0_lv = (ri.get("rank_list") or [{}])[0].get("level_list") or []
l1 = [lv for lv in r0_lv if lv.get("net_layer") == 1]
print("__MA_JSON__" + json.dumps({"host": os.uname().nodename, "l1": l1, "a": a, "b": b, "c": c}))
"""
    rep = mw.run_entry_python(parsed["entry"], key_file, remote_py, timeout=45, ssh_bin=ssh_bin)
    print("HOST=" + str(rep.get("host")))
    print("L1=" + json.dumps(rep.get("l1"), ensure_ascii=False))
    for k in ("a", "b", "c"):
        x = rep.get(k) or {}
        print(f"=== {x.get('label')} ===")
        print("BW_CLOS=" + str(((x.get("bw") or {}).get("clos") or {}).get("p50")) +
              " SLOW_US=" + str((x.get("slow_us") or {}).get("p50")) +
              " COMP=" + str(x.get("completion")) +
              " SLOTS=" + str(x.get("slots")) +
              " DB=" + str(x.get("doorbells")))
        print("LEDGER0=" + json.dumps(x.get("ledger0")))
        print("RANK_US=" + json.dumps(x.get("rank_us_sample")))
        print("LOG=" + " | ".join(x.get("log_head") or [])[:500])


if __name__ == "__main__":
    main()
