#!/usr/bin/env python3
"""Green driver: probe all 16 workers, pass reachable ones to worker-0 which auto-picks 4 idle Pod-A + 4 idle Pod-B."""
import base64, json, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import modelarts_workers as mw


def main():
    job_text = (HERE / "job_page.txt").read_text(encoding="utf-8")
    parsed = mw.parse_job_text(job_text)
    key_file = mw.resolve_key_file(parsed, None, None)
    port_range = mw.parse_port_range("30000:30200")
    ssh_bin = mw.find_openssh_tool("ssh") or "ssh"

    conn = mw.run_remote(
        parsed=parsed, key_file=key_file, port_range=port_range, fallback_end=31000,
        exec_cmd="hostname", selected_workers=None, timeout=60,
    )
    workers_payload = [
        {"name": w["name"], "ip": w["ip"],
         "ssh_target": w.get("ssh_target") or w["ip"],
         "ssh_port": w["ssh_port"], "host": (w.get("stdout") or "").strip()}
        for w in (conn.get("workers") or [])
        if w.get("ok") and w.get("ssh_port")
    ]
    if len(workers_payload) < 8:
        raise RuntimeError(f"fewer than 8 reachable workers: {len(workers_payload)} {conn}")

    template = (HERE / "remote_opt_fullmesh.py").read_text(encoding="utf-8")
    overlay_b64 = (HERE / "opt_fullmesh_overlay.tar.gz.b64").read_text(encoding="ascii").strip()
    b64_workers = base64.b64encode(json.dumps(workers_payload).encode()).decode("ascii")
    script = template.replace(
        'ALL_WORKERS = json.loads("__WORKERS_JSON_B64__")',
        f'ALL_WORKERS = json.loads(base64.b64decode("{b64_workers}").decode())',
    ).replace(
        'OVERLAY_B64 = "__OVERLAY_TAR_GZ_B64__"',
        f'OVERLAY_B64 = "{overlay_b64}"',
    )
    report = mw.run_entry_python(parsed["entry"], key_file, script, timeout=600, ssh_bin=ssh_bin)
    print("REACHABLE=" + str(len(workers_payload)))
    print("SELECTED=" + ",".join(report.get("selected") or []))
    print(f"OK={report.get('ok')} ELAPSED={report.get('elapsed_s')} RESTORE={report.get('restore_ok')} CNT={len(report.get('csv') or [])}")
    print("RUN_ROOT=" + str(report.get("run_root")))
    if report.get("errs"):
        print("ERRS=" + json.dumps(report["errs"], ensure_ascii=False))
    if report.get("error"):
        print("ERROR=" + str(report.get("error")))
    print("HEADER=mode,rb,kernel_us,tot_bw,clos_bw,clos_indep_bw,mesh_indep_bw,six_bw,two_bw,mesh_us,clos_us")
    for row in (report.get("csv") or []):
        print(row)
    if not report.get("ok"):
        sys.stderr.write(f"FAILED: {report.get('error')} errs={report.get('errs')}\n")
        sys.exit(1)


if __name__ == "__main__":
    main()
