#!/usr/bin/env python3
"""Green driver: fetch 10b408f3, upload repo, run TileXR Profiling BS=1024 benchmark."""
import base64, json, subprocess, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import modelarts_workers as mw

COMMIT = "10b408f3d879c51a48ca703121de0203574a1421"
USER = "d00943142"
REMOTE_REPO = f"/mnt/sfsturbo/tilexr/workspaces/{USER}/repos/TileXR-dispatch-10b408f3"
ALL_12 = [f"worker-{i}" for i in range(12)]


def prepare_repo():
    cache_dir = Path.cwd() / "tilexr_cache" / "TileXR-dispatch-47073edb"
    subprocess.run(["git", "-C", str(cache_dir), "fetch", "origin", "codex/dispatch-read-write-bandwidth"],
                   check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    subprocess.run(["git", "-C", str(cache_dir), "checkout", "--force", COMMIT],
                   check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return cache_dir


def main():
    repo_dir = prepare_repo()
    job_text = (HERE / "job_page.txt").read_text(encoding="utf-8")
    parsed = mw.parse_job_text(job_text)
    key_file = mw.resolve_key_file(parsed, None, None)
    port_range = mw.parse_port_range("30000:30200")
    ssh_bin = mw.find_openssh_tool("ssh") or "ssh"

    up = mw.upload_to_cluster(
        parsed=parsed, key_file=key_file, port_range=port_range, fallback_end=31000,
        src_path=repo_dir, dest_path=REMOTE_REPO, kind="repo",
        workspace_user=USER, namespace="tilexr", explicit_nfs_mount="/mnt/sfsturbo", timeout=240,
    )
    if not up.get("ok"):
        raise RuntimeError(f"upload failed: {up}")

    conn = mw.run_remote(
        parsed=parsed, key_file=key_file, port_range=port_range, fallback_end=31000,
        exec_cmd="hostname", selected_workers=ALL_12, timeout=60,
    )
    if not conn.get("all_ok"):
        raise RuntimeError(f"connect failed: {conn}")
    workers_payload = [
        {"name": w["name"], "ip": w["ip"],
         "ssh_target": w.get("ssh_target") or w["ip"],
         "ssh_port": w["ssh_port"], "host": (w.get("stdout") or "").strip()}
        for w in conn["workers"]
    ]

    template = (HERE / "remote_phase_swap.py").read_text(encoding="utf-8")
    b64_workers = base64.b64encode(json.dumps(workers_payload).encode()).decode("ascii")
    script = template.replace(
        'ALL_WORKERS = json.loads("__WORKERS_JSON_B64__")',
        f'ALL_WORKERS = json.loads(base64.b64decode("{b64_workers}").decode())',
    )
    report = mw.run_entry_python(parsed["entry"], key_file, script, timeout=540, ssh_bin=ssh_bin)
    print(f"OK={report.get('ok')} ELAPSED={report.get('elapsed_s')} SP={report.get('sp_ok')} DP={report.get('dp_ok')} RESTORE_4_7={report.get('restore_4_7')} RESTORE={report.get('restore_ok')}")
    print("RUN_ROOT=" + str(report.get("run_root")))
    if report.get("error"):
        print("ERROR=" + str(report.get("error")))
    print("HEADER=topo,qps,mode,bs,rb,kernel_us,acl_us,tot_bw,clos_bw,six_us,two_us,mesh_us,p0_sub,p0_drn,p1_sub,p1_drn,s_p0m,s_p0x,s_p1m,s_p1x,t_p0m,t_p0x,t_p1m,t_p1x")
    for row in (report.get("csv") or []):
        print(row)
    if not report.get("ok"):
        sys.stderr.write(f"FAILED: {report.get('error')} sp_diag={str(report.get('sp_diag',''))[:400]} dp_diag={str(report.get('dp_diag',''))[:400]}\n")
        sys.exit(1)


if __name__ == "__main__":
    main()
