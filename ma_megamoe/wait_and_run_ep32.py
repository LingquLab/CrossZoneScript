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
PORT = "32364"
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
        "-i",
        key,
        "-o",
        "StrictHostKeyChecking=no",
        "-o",
        "BatchMode=yes",
        "-o",
        "ConnectTimeout=15",
        "-p",
        PORT,
        f"root@{HOST}",
    ]


def main():
    key = find_key()
    remote_py = Path(__file__).resolve().parent / "remote_wait_run_ep32.py"
    assert remote_py.is_file(), f"missing {remote_py}"

    with open(remote_py, "rb") as f:
        p = subprocess.run(
            ssh_base(key) + ["python3 -"],
            stdin=f,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=860,
        )
    lines = [ln for ln in p.stdout.splitlines() if ln.strip().startswith("{")]
    assert lines, f"no json rc={p.returncode} out={p.stdout[-500:]} err={p.stderr[-500:]}"
    res = json.loads(lines[-1])

    # If run completed and archived 4 files, pull them to Green Windows via banner-safe base64 tar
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
