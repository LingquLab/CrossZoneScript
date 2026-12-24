#!/usr/bin/env python3
"""Green driver: upload 08ea9037, rebuild urma_bench, run 2-node uni P2P + 4-node 32P + 8-node 64P pure CLOS."""
import base64, json, subprocess, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import modelarts_workers as mw

COMMIT = "08ea90378b3e3cafeff641cb397c1b0ef79ee988"
USER = "d00943142"
REMOTE_REPO = f"/mnt/sfsturbo/tilexr/workspaces/{USER}/repos/TileXR-dispatch-08ea9037"
TOUCH_8 = ["worker-0", "worker-1", "worker-2", "worker-3", "worker-8", "worker-9", "worker-10", "worker-11"]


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
        exec_cmd="hostname", selected_workers=TOUCH_8, timeout=60,
    )
    if not conn.get("all_ok"):
        raise RuntimeError(f"connect failed: {conn}")
    workers_payload = [
        {"name": w["name"], "ip": w["ip"],
         "ssh_target": w.get("ssh_target") or w["ip"],
         "ssh_port": w["ssh_port"], "host": (w.get("stdout") or "").strip()}
        for w in conn["workers"]
    ]

    template = (HERE / "remote_clos_scale_and_uni.py").read_text(encoding="utf-8")
    b64_workers = base64.b64encode(json.dumps(workers_payload).encode()).decode("ascii")
    script = template.replace(
        'ALL_WORKERS = json.loads("__WORKERS_JSON_B64__")',
        f'ALL_WORKERS = json.loads(base64.b64decode("{b64_workers}").decode())',
    )
    report = mw.run_entry_python(parsed["entry"], key_file, script, timeout=660, ssh_bin=ssh_bin)
    print("HOSTS=" + ",".join(f"{w['name']}:{w['host']}" for w in workers_payload))
    print(f"OK={report.get('ok')} ELAPSED={report.get('elapsed_s')} RESTORE={report.get('restore_ok')} CNT={len(report.get('csv') or [])}")
    print("RUN_ROOT=" + str(report.get("run_root")))
    if report.get("errs"):
        print("ERRS=" + json.dumps(report["errs"], ensure_ascii=False))
    if report.get("error"):
        print("ERROR=" + str(report.get("error")))
    print("HEADER=tag,mode,rb,kernel_us,clos_bw,six_bw,two_bw")
    for row in (report.get("csv") or []):
        print(row)
    if not report.get("ok"):
        sys.stderr.write(f"FAILED: {report.get('error')} errs={report.get('errs')}\n")
        sys.exit(1)


if __name__ == "__main__":
    main()
