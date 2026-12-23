#!/usr/bin/env python3
"""Green driver: fetch 90e7d173, upload repo, run same-pod 64P (worker-0..7) BS=1024 benchmark."""
import base64, json, shutil, subprocess, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import modelarts_workers as mw

COMMIT = "90e7d1739a8a6390fab74f2c56f132d176c950e3"
USER = "d00943142"
REPO_NAME = "TileXR-dispatch-90e7d173"
REMOTE_REPO = f"/mnt/sfsturbo/tilexr/workspaces/{USER}/repos/{REPO_NAME}"
SELECTED = [(f"worker-{i}", i) for i in range(8)]
SELECTED_NAMES = [w for w, _ in SELECTED]


def prepare_repo():
    cache_dir = Path.cwd() / "tilexr_cache" / "TileXR-dispatch-47073edb"
    if not (cache_dir / ".git").exists():
        cache_dir.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "clone", "--depth", "20", "--branch", "codex/dispatch-read-write-bandwidth",
                        "--single-branch", "https://github.com/LingquLab/TileXR.git", str(cache_dir)],
                       check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    subprocess.run(["git", "-C", str(cache_dir), "fetch", "origin", "codex/dispatch-read-write-bandwidth"],
                   check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    subprocess.run(["git", "-C", str(cache_dir), "checkout", "--force", COMMIT],
                   check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    subprocess.run(["git", "-C", str(cache_dir), "submodule", "update", "--init", "--depth", "1",
                    "3rdparty/spdlog", "3rdparty/picojson"],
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
        exec_cmd="hostname", selected_workers=SELECTED_NAMES, timeout=60,
    )
    if not conn.get("all_ok"):
        raise RuntimeError(f"connect failed: {conn}")
    w_map = {w["name"]: w for w in conn["workers"]}
    workers_payload = [
        {"name": wn, "node_index": idx, "ip": w_map[wn]["ip"],
         "ssh_target": w_map[wn].get("ssh_target") or w_map[wn]["ip"],
         "ssh_port": w_map[wn]["ssh_port"], "host": (w_map[wn].get("stdout") or "").strip()}
        for wn, idx in SELECTED
    ]

    template = (HERE / "remote_same_pod.py").read_text(encoding="utf-8")
    b64_workers = base64.b64encode(json.dumps(workers_payload).encode()).decode("ascii")
    script = template.replace(
        'WORKERS = json.loads("__WORKERS_JSON_B64__")',
        f'WORKERS = json.loads(base64.b64decode("{b64_workers}").decode())',
    )
    report = mw.run_entry_python(parsed["entry"], key_file, script, timeout=600, ssh_bin=ssh_bin)
    # Print compact text/CSV only (never triggers WAF 403)
    print(f"OK={report.get('ok')} ELAPSED={report.get('elapsed_s')} STOP={report.get('stop_ok')} RESTORE={report.get('restore_ok')} R1={report.get('r1_ok')} R2={report.get('r2_ok')} R3={report.get('r3_ok')} R4={report.get('r4_ok')}")
    print("HOSTS=" + ",".join(report.get("hosts") or []))
    print("RUN_ROOT=" + str(report.get("run_root")))
    if report.get("error"):
        print("ERROR=" + str(report.get("error")))
    if report.get("r3_err"):
        print("R3_ERR=" + str(report.get("r3_err"))[:400])
    print("HEADER=phase,mode,bs,rb,pack,db,qps,p50_us,tot_bw,clos_bw,mesh_bw")
    for row in (report.get("csv") or []):
        print(row)
    if not report.get("ok"):
        sys.stderr.write(f"FAILED: {report.get('error')} r1={report.get('r1_ok')} r2={report.get('r2_ok')} restore={report.get('restore_ok')}\n")
        sys.exit(1)


if __name__ == "__main__":
    main()
