#!/usr/bin/env python3
"""Green driver: run dual-pod 16:8 BS=1024 fine 10K-20K + coarse 32K-128K ramp on new job 5acee339."""
import base64, json, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import modelarts_workers as mw

DUAL_8 = ["worker-0", "worker-1", "worker-2", "worker-3", "worker-8", "worker-9", "worker-10", "worker-11"]


def main():
    job_text = (HERE / "job_page.txt").read_text(encoding="utf-8")
    parsed = mw.parse_job_text(job_text)
    key_file = mw.resolve_key_file(parsed, None, None)
    port_range = mw.parse_port_range("30000:30200")
    ssh_bin = mw.find_openssh_tool("ssh") or "ssh"

    conn = mw.run_remote(
        parsed=parsed, key_file=key_file, port_range=port_range, fallback_end=31000,
        exec_cmd="hostname", selected_workers=DUAL_8, timeout=60,
    )
    if not conn.get("all_ok"):
        raise RuntimeError(f"connect failed: {conn}")
    workers_payload = [
        {"name": w["name"], "ip": w["ip"],
         "ssh_target": w.get("ssh_target") or w["ip"],
         "ssh_port": w["ssh_port"], "host": (w.get("stdout") or "").strip()}
        for w in conn["workers"]
    ]

    template = (HERE / "remote_16_8_dual_ramp.py").read_text(encoding="utf-8")
    b64_workers = base64.b64encode(json.dumps(workers_payload).encode()).decode("ascii")
    script = template.replace(
        'ALL_WORKERS = json.loads("__WORKERS_JSON_B64__")',
        f'ALL_WORKERS = json.loads(base64.b64decode("{b64_workers}").decode())',
    )
    report = mw.run_entry_python(parsed["entry"], key_file, script, timeout=780, ssh_bin=ssh_bin)
    print("HOSTS=" + ",".join(f"{w['name']}:{w['host']}" for w in workers_payload))
    print(f"OK={report.get('ok')} ELAPSED={report.get('elapsed_s')} STOPPED_TRAIN={report.get('stopped_train_nodes')} RESTORE={report.get('restore_ok')} CNT={len(report.get('csv') or [])}")
    print("RUN_ROOT=" + str(report.get("run_root")))
    if report.get("errs"):
        print("ERRS=" + json.dumps(report["errs"], ensure_ascii=False))
    if report.get("error"):
        print("ERROR=" + str(report.get("error")))
    print("HEADER=tag,mode,rb,kernel_us,tot_bw,clos_bw,six_us,two_us,mesh_us")
    for row in (report.get("csv") or []):
        print(row)
    if not report.get("ok"):
        sys.stderr.write(f"FAILED: {report.get('error')} errs={report.get('errs')}\n")
        sys.exit(1)


if __name__ == "__main__":
    main()
