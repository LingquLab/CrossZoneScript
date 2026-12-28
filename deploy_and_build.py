import io
import os
import re
import subprocess
import sys
import tarfile
from pathlib import Path


def clean(s: str) -> str:
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", s.replace("\r\n", "\n").replace("\r", "\n"))


def make_tar_gz(src_dir: Path) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for p in sorted(src_dir.rglob("*")):
            if "__pycache__" in p.parts or p.suffix == ".pyc":
                continue
            rel = p.relative_to(src_dir)
            if p.is_file():
                data = p.read_bytes().replace(b"\r\n", b"\n")
                info = tarfile.TarInfo(name=str(rel).replace("\\", "/"))
                info.size = len(data)
                info.mode = 0o755 if p.suffix in (".sh", ".py") else 0o644
                tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def ssh_cmd(key: str, remote_cmd: str) -> list[str]:
    return [
        "ssh", "-i", key,
        "-o", "BatchMode=yes",
        "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null",
        "-o", "ConnectTimeout=15",
        "-o", "LogLevel=ERROR",
        "-p", "30350",
        "root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com",
        remote_cmd,
    ]


def main() -> int:
    key = os.path.join(os.path.expanduser("~"), ".ssh", "public_huabei3_fp8.pem")
    if not os.path.isfile(key):
        print(f"Missing SSH key: {key}", file=sys.stderr)
        return 2

    src_dir = Path(__file__).resolve().parent / "nic_hbm_bench"
    if not src_dir.is_dir():
        print(f"Missing source dir: {src_dir}", file=sys.stderr)
        return 2

    tar_bytes = make_tar_gz(src_dir)
    print(f"PACKED_TAR_BYTES: {len(tar_bytes)}")

    upload_cmd = (
        "mkdir -p /mnt/sfsturbo/tilexr/workspaces/admin/repos/nic_hbm_bench.staging && "
        "rm -rf /mnt/sfsturbo/tilexr/workspaces/admin/repos/nic_hbm_bench.staging/* && "
        "tar -xzf - -C /mnt/sfsturbo/tilexr/workspaces/admin/repos/nic_hbm_bench.staging && "
        "rm -rf /mnt/sfsturbo/tilexr/workspaces/admin/repos/nic_hbm_bench.prev && "
        "if [ -d /mnt/sfsturbo/tilexr/workspaces/admin/repos/nic_hbm_bench ]; then "
        "mv /mnt/sfsturbo/tilexr/workspaces/admin/repos/nic_hbm_bench /mnt/sfsturbo/tilexr/workspaces/admin/repos/nic_hbm_bench.prev; fi && "
        "mv /mnt/sfsturbo/tilexr/workspaces/admin/repos/nic_hbm_bench.staging /mnt/sfsturbo/tilexr/workspaces/admin/repos/nic_hbm_bench && "
        "rm -rf /mnt/sfsturbo/tilexr/workspaces/admin/repos/nic_hbm_bench.prev && "
        "echo UPLOAD_OK"
    )
    p_up = subprocess.run(ssh_cmd(key, upload_cmd), input=tar_bytes, capture_output=True, timeout=60)
    up_out = clean(p_up.stdout.decode("utf-8", errors="replace"))
    up_err = clean(p_up.stderr.decode("utf-8", errors="replace"))
    print(f"UPLOAD_RC: {p_up.returncode}")
    for line in up_out.splitlines():
        if "UPLOAD_OK" in line:
            print(line)
    if p_up.returncode != 0:
        print(up_out[-2000:] + "\n" + up_err[-2000:], file=sys.stderr)
        return p_up.returncode

    build_sh = r"""
set -euo pipefail
source /usr/local/Ascend/ascend-toolkit/set_env.sh
export TILEXR_PREFIX=/mnt/sfsturbo/tilexr/workspaces/admin/installs/clock_34ce94e_noprof_fix
export DEEP_GEMM_INCLUDE_DIR=/mnt/sfsturbo/tilexr/workspaces/admin/repos/DeepGEMM-Ascend-dispatch-opt/deep_gemm/include
REPO=/mnt/sfsturbo/tilexr/workspaces/admin/repos/nic_hbm_bench
LOCAL_BUILD=/tmp/tilexr/admin/nic_hbm_bench_build
rm -rf "$LOCAL_BUILD"
mkdir -p "$LOCAL_BUILD" "$REPO/build"
bash "$REPO/build.sh" "$LOCAL_BUILD"
cp -f "$LOCAL_BUILD/nic_hbm_bench.o" "$REPO/build/nic_hbm_bench.o.tmp"
cp -f "$LOCAL_BUILD/nic_hbm_bench_host" "$REPO/build/nic_hbm_bench_host.tmp"
mv -f "$REPO/build/nic_hbm_bench.o.tmp" "$REPO/build/nic_hbm_bench.o"
mv -f "$REPO/build/nic_hbm_bench_host.tmp" "$REPO/build/nic_hbm_bench_host"
ls -lh "$REPO/build/nic_hbm_bench.o" "$REPO/build/nic_hbm_bench_host"
for idx in 1 2 3 8 9 10 11; do
  h="ma-job-f3a20d18-0add-4d70-a453-35ef24717764-worker-${idx}.ma-job-f3a20d18-0add-4d70-a453-35ef24717764"
  ssh -n -o BatchMode=yes -o StrictHostKeyChecking=no -o ConnectTimeout=5 -p 2222 "root@${h}" "ls -la $REPO/build >/dev/null" 2>/dev/null || true
done
echo "SYNC_AND_BUILD_OK"
""".lstrip()

    p_b = subprocess.run(ssh_cmd(key, "bash -s"), input=build_sh.encode("utf-8"), capture_output=True, timeout=240)
    b_out = clean(p_b.stdout.decode("utf-8", errors="replace"))
    b_err = clean(p_b.stderr.decode("utf-8", errors="replace"))
    print(f"BUILD_RC: {p_b.returncode}")
    # Strip ModelArts banner lines before printing
    lines = b_out.splitlines()
    start_idx = 0
    for i, ln in enumerate(lines):
        if ln.startswith("=== [1/3]") or ln.startswith("BUILT OK") or ln.startswith("SYNC_AND_BUILD_OK"):
            start_idx = i
            break
    print("\n".join(lines[start_idx:])[:20000])
    if p_b.returncode != 0:
        print((b_out[-1500:] + "\n" + b_err[-1500:])[-2800:], file=sys.stderr)
        return p_b.returncode
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
