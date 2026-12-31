import base64
import glob
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile

HOST = "csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com"
PORT = "31837"
GREEN_DEST_ROOT = Path(r"D:\ChenBohao\10-MegaMoe\01-Result")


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


def main():
    key = find_key()
    remote_py = Path(__file__).resolve().parent / "remote_run_ep64_dgsw.py"
    # M256xN256 + No-Ring (1039913443) + flags=64887 (60791 BatchGmm2 | SkipCombine) + w_pace_gbps=24 + split32=1
    remote_cmd = "python3 - pooled_full5_256 1039913443 64887 24 1 gsw1d_m256n256_batchg2_noring_split32_dgsw_gbps24 29732"
    with open(remote_py, "rb") as f:
        p = subprocess.run(
            ssh_base(key) + [remote_cmd],
            stdin=f,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=300,
        )
    lines = [ln for ln in p.stdout.splitlines() if ln.strip().startswith("{")]
    assert lines, f"no json rc={p.returncode} out={p.stdout[-400:]} err={p.stderr[-400:]}"
    res = json.loads(lines[-1])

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
