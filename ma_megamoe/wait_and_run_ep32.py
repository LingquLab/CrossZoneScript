import base64
import glob
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import time

HOST = "csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com"
PORT = "32364"
GREEN_DEST_ROOT = Path(r"D:\ChenBohao\10-MegaMoe\01-Result")
MAX_WAIT_S = 600
POLL_INTERVAL_S = 25
CONFIRM_GAP_S = 12


def find_key():
    keys = [
        p
        for p in glob.glob(os.path.expanduser("~/.ssh/*public_huabei3_fp8*"))
        if not p.endswith(".pub")
    ]
    assert keys, "missing public_huabei3_fp8 private key"
    return keys[0]


def ssh_base(key):
    return [
        "ssh",
        "-i", key,
        "-o", "StrictHostKeyChecking=no",
        "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=15",
        "-o", "ServerAliveInterval=15",
        "-o", "ServerAliveCountMax=4",
        "-p", PORT,
        f"root@{HOST}",
    ]


def run_remote_py(key, py_path: Path, extra_args=None, timeout=60):
    remote_cmd = "python3 -"
    if extra_args:
        remote_cmd += " " + " ".join(extra_args)
    with open(py_path, "rb") as f:
        p = subprocess.run(
            ssh_base(key) + [remote_cmd],
            stdin=f,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout,
        )
    lines = [ln for ln in p.stdout.splitlines() if ln.strip().startswith("{")]
    if not lines:
        return None, f"rc={p.returncode} out={p.stdout[-300:]} err={p.stderr[-300:]}"
    return json.loads(lines[-1]), ""


def find_idle_group(groups, workers):
    by_w = {w["w"]: w for w in workers}
    for g in groups:
        if all(
            by_w.get(wi, {}).get("rc") == 0
            and by_w.get(wi, {}).get("data")
            and by_w[wi]["data"].get("procs", 1) == 0
            for wi in g
        ):
            return g
    return None


def main():
    key = find_key()
    here = Path(__file__).resolve().parent
    probe_py = here / "remote_probe_once.py"
    run_py = here / "remote_run_ep32.py"

    t_start = time.time()
    polls = 0
    selected = None
    last_probe = None
    probe_errs = 0

    while True:
        polls += 1
        data, err = run_remote_py(key, probe_py, timeout=45)
        if data is None:
            probe_errs += 1
            if probe_errs >= 4:
                raise RuntimeError(f"probe failed 4x: {err}")
            time.sleep(10)
            continue
        probe_errs = 0
        last_probe = data
        groups = data.get("groups", [[0, 1, 2, 3], [4, 5, 6, 7]])
        cand = find_idle_group(groups, data.get("workers", []))
        if cand is not None:
            time.sleep(CONFIRM_GAP_S)
            data2, err2 = run_remote_py(key, probe_py, timeout=45)
            if data2 is not None:
                last_probe = data2
                if find_idle_group([cand], data2.get("workers", [])) is not None:
                    selected = cand
                    break
        if time.time() - t_start >= MAX_WAIT_S:
            print(
                json.dumps(
                    {
                        "status": "BUSY_WAIT_TIMEOUT",
                        "polls": polls,
                        "waited_s": round(time.time() - t_start, 1),
                        "groups": groups,
                        "level_groups": last_probe.get("level_groups", {}),
                        "existing_runs": last_probe.get("existing_runs", []),
                        "last_workers": last_probe.get("workers", []),
                    },
                    ensure_ascii=False,
                )
            )
            return
        time.sleep(POLL_INTERVAL_S)

    by_w = {w["w"]: w for w in last_probe["workers"]}
    master_ip = by_w[selected[0]]["data"]["ip"]
    sel_csv = ",".join(str(x) for x in selected)
    res, err = run_remote_py(key, run_py, extra_args=[sel_csv, master_ip], timeout=300)
    assert res is not None, f"run failed: {err}"
    res["waited_s"] = round(time.time() - t_start, 1)
    res["polls"] = polls

    if res.get("status") == "RAN" and res.get("arch_rc") == 0 and res.get("sfs_run_dir"):
        sfs_dir = res["sfs_run_dir"]
        run_name = res["run_name"]
        dl_cmd = (
            f"python3 -c \"import base64, subprocess; "
            f"b=subprocess.check_output(['tar','-czf','-','-C',{sfs_dir!r},'.']); "
            f"print('===B64_BEGIN==='); print(base64.b64encode(b).decode()); print('===B64_END===')\""
        )
        pd = subprocess.run(
            ssh_base(key) + [dl_cmd],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=120,
        )
        out_d = pd.stdout
        if "===B64_BEGIN===" in out_d and "===B64_END===" in out_d:
            b64_blob = out_d.split("===B64_BEGIN===", 1)[1].split("===B64_END===", 1)[0].strip()
            raw = base64.b64decode(b64_blob)
            dest_dir = GREEN_DEST_ROOT / run_name
            dest_dir.mkdir(parents=True, exist_ok=True)
            with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as tf:
                tf.extractall(dest_dir)
            unpacked = sorted(
                [{"path": str(fp), "bytes": fp.stat().st_size} for fp in dest_dir.iterdir() if fp.is_file()],
                key=lambda x: x["path"],
            )
            res["green_dest"] = str(dest_dir)
            res["green_files"] = unpacked
        else:
            res["green_download_err"] = f"rc={pd.returncode} out={out_d[-200:]} err={pd.stderr[-200:]}"

    print(json.dumps(res, ensure_ascii=False))
    if res.get("status") == "RAN" and not res.get("all_ok"):
        sys.exit(1)


if __name__ == "__main__":
    main()
