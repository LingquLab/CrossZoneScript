#!/usr/bin/env python3
"""Fetch TileXR PR #229 on green, stream to 141.62.19.18 & .63, build and check 8P readiness."""
import concurrent.futures
import glob
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile

HOSTS = ["141.62.19.18", "141.62.19.63"]
PR_SHA = "f2aa9752753e8999b37a40df6281a31bc042aa81"
REPO_URL = "https://github.com/LingquLab/TileXR.git"
REMOTE_DIR = "/root/tilexr-pr229"

REMOTE_BUILD_PY = r'''import glob
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

REMOTE_DIR = "/root/tilexr-pr229"
EXPECTED_SHA = "f2aa9752753e8999b37a40df6281a31bc042aa81"


def run_bash(cmd, timeout=240, cwd=REMOTE_DIR):
    p = subprocess.run(
        ["bash", "-c", cmd],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    return p.returncode, (p.stdout or "").strip(), (p.stderr or "").strip()


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def extract_objects_with_key(text, key):
    objs = []
    needle = '"' + key + '"'
    pos = 0
    while True:
        pos = text.find(needle, pos)
        if pos == -1:
            break
        begin = text.rfind("{", 0, pos)
        if begin == -1:
            pos += 1
            continue
        depth = 0
        in_str = False
        esc = False
        end_idx = -1
        for i in range(begin, len(text)):
            ch = text[i]
            if in_str:
                if not esc and ch == "\\":
                    esc = True
                elif ch == '"' and not esc:
                    in_str = False
                else:
                    esc = False
                continue
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    objs.append(text[begin:i + 1])
                    pos = i + 1
                    end_idx = i
                    break
        if end_idx == -1:
            break
    return objs


def json_str(obj, field):
    m = re.search(r'"' + re.escape(field) + r'"\s*:\s*"([^"]*)"', obj)
    return m.group(1) if m else ""


def json_uint(obj, field):
    m = re.search(r'"' + re.escape(field) + r'"\s*:\s*"?([0-9]+)"?', obj)
    return int(m.group(1)) if m else None


def json_str_arr(obj, field):
    m = re.search(r'"' + re.escape(field) + r'"\s*:\s*\[([^\]]*)\]', obj)
    if not m:
        return []
    return re.findall(r'"([^"]*)"', m.group(1))


def validate_rootinfo(path):
    try:
        content = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False, "unreadable"
    topo_path = json_str(content, "topo_file_path")
    if not topo_path or not os.path.isfile(topo_path):
        return False, f"missing_topo:{topo_path}"
    dev_to_local = {}
    port_to_eid = {}
    for robj in extract_objects_with_key(content, "device_id"):
        did = json_uint(robj, "device_id")
        lid = json_uint(robj, "local_id")
        if did is None or lid is None:
            continue
        dev_to_local[did] = lid
        for aobj in extract_objects_with_key(robj, "addr"):
            addr = json_str(aobj, "addr")
            if len(addr) == 32 and all(c in "0123456789abcdefABCDEF" for c in addr):
                for port in json_str_arr(aobj, "ports"):
                    port_to_eid.setdefault(lid, {})[port] = addr
    if not all(d in dev_to_local for d in range(8)):
        return False, f"devices:{sorted(dev_to_local.keys())}"
    try:
        topo_text = Path(topo_path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False, "topo_unreadable"
    edges = []
    for eobj in extract_objects_with_key(topo_text, "local_a"):
        la = json_uint(eobj, "local_a")
        lb = json_uint(eobj, "local_b")
        if la is None or lb is None:
            continue
        edges.append((la, lb, json_str_arr(eobj, "local_a_ports"), json_str_arr(eobj, "local_b_ports")))
    for src_dev in range(8):
        for dst_dev in range(8):
            if src_dev == dst_dev:
                continue
            la = dev_to_local[src_dev]
            lb = dev_to_local[dst_dev]
            matched_port = None
            for ea, eb, pa, pb in edges:
                if ea == la and eb == lb and pa:
                    matched_port = pa[0]
                    break
                if eb == la and ea == lb and pb:
                    matched_port = pb[0]
                    break
            if not matched_port or matched_port not in port_to_eid.get(la, {}):
                return False, f"missing_route:{src_dev}->{dst_dev}"
    return True, topo_path


def find_best_rootinfo():
    preferred = [
        "/etc/hccl_rootinfo.json",
        "/etc/hccl_rootinfo-all.json",
        "/etc/hccl_rootinfo_1125.json",
        "/etc/hccl_rootinfo_1124.json",
        "/etc/hccl_rootinfo.json_bak",
        "/etc/hccl_rootinfo.json.1102",
        "/root/hccl_rootinfo.json.bak",
    ]
    all_cands = list(preferred)
    for pat in ("/etc/*rootinfo*", "/root/*rootinfo*"):
        for p in sorted(glob.glob(pat)):
            if p not in all_cands and not p.endswith(".empty.bak"):
                all_cands.append(p)
    valid = []
    rejected = []
    for cand in all_cands:
        if not os.path.isfile(cand):
            continue
        ok, detail = validate_rootinfo(cand)
        if ok:
            valid.append({"path": cand, "topo": detail})
        else:
            rejected.append(f"{os.path.basename(cand)}:{detail}")
    return valid, rejected


def main():
    res = {}
    rc_co, _, err_co = run_bash(
        f"git config core.autocrlf false && git checkout -f -B pr-229 {EXPECTED_SHA}",
        timeout=30,
    )
    if rc_co != 0:
        res["error"] = f"git checkout failed: rc={rc_co} err={err_co}"
        print("===BEGIN===" + json.dumps(res) + "===END===")
        return
    rc, head, err = run_bash("git rev-parse HEAD", timeout=10)
    res["git_head"] = head
    if rc != 0 or head != EXPECTED_SHA:
        res["error"] = f"unexpected HEAD: rc={rc} head={head} err={err}"
        print("===BEGIN===" + json.dumps(res) + "===END===")
        return

    build_script = """
set -euo pipefail
if [ -f /usr/local/Ascend/ascend-toolkit/set_env.sh ]; then
    set +u
    source /usr/local/Ascend/ascend-toolkit/set_env.sh
    set -u
elif [ -f /usr/local/Ascend/cann-9.2.0/set_env.sh ]; then
    set +u
    source /usr/local/Ascend/cann-9.2.0/set_env.sh
    set -u
fi
export ASCEND_HOME_PATH="${ASCEND_HOME_PATH:-/usr/local/Ascend/cann-9.2.0}"
export ASCEND_DRIVER_PATH="${ASCEND_DRIVER_PATH:-/usr/local/Ascend/driver}"

rm -rf build install
cmake -S . -B build \
    -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_INSTALL_PREFIX="/root/tilexr-pr229/install" \
    -DTILEXR_BUILD_CCU_DEVICE=ON \
    -DTILEXR_CCU_ENABLE_DFX=ON \
    -DTILEXR_BUILD_UNITEST=OFF
cmake --build build --target tile-comm -j16
cmake --install build

TILE_LIBDIR="/root/tilexr-pr229/install/lib64"
if [ ! -f "${TILE_LIBDIR}/libtile-comm.so" ]; then
    TILE_LIBDIR="/root/tilexr-pr229/install/lib"
fi
test -f "${TILE_LIBDIR}/libtile-comm.so"
test -f "${TILE_LIBDIR}/tilexr/kernels/ccu_send.o"

g++ -O2 -std=c++14 tests/ccu/ccu_send_api_integration.cpp \
    -I"/root/tilexr-pr229/install/include" \
    -I"${ASCEND_HOME_PATH}/aarch64-linux/include" \
    -I"${ASCEND_HOME_PATH}/include" \
    -L"${TILE_LIBDIR}" \
    -L"${ASCEND_HOME_PATH}/aarch64-linux/lib64" \
    -L"${ASCEND_HOME_PATH}/lib64" \
    -Wl,-rpath,"${TILE_LIBDIR}:${ASCEND_HOME_PATH}/aarch64-linux/lib64:${ASCEND_DRIVER_PATH}/lib64/driver" \
    -ltile-comm -lascendcl -ldl \
    -o build/ccu_send_api_integration

echo "${TILE_LIBDIR}" > build/tile_libdir.txt
"""
    rc, b_out, b_err = run_bash(build_script, timeout=210)
    res["build_rc"] = rc
    if rc != 0:
        res["build_err"] = (b_err + "\n" + b_out)[-1200:]
        print("===BEGIN===" + json.dumps(res) + "===END===")
        return

    libdir = Path(REMOTE_DIR, "build/tile_libdir.txt").read_text(encoding="utf-8").strip()
    lib_so = os.path.join(libdir, "libtile-comm.so")
    kernel_o = os.path.join(libdir, "tilexr/kernels/ccu_send.o")
    probe_bin = os.path.join(REMOTE_DIR, "build/ccu_send_api_integration")
    res["libdir"] = libdir
    res["hashes"] = {
        "libtile_comm_so": sha256_file(lib_so),
        "ccu_send_o": sha256_file(kernel_o),
        "ccu_send_api_integration": sha256_file(probe_bin),
    }

    valid_roots, rejected_roots = find_best_rootinfo()
    res["valid_rootinfos"] = valid_roots[:5]
    if not valid_roots:
        res["rejected_rootinfos"] = rejected_roots[:10]
    chosen_root = valid_roots[0]["path"] if valid_roots else ""
    res["chosen_rootinfo"] = chosen_root

    env_helper = f"""#!/usr/bin/env bash
if [ -f /usr/local/Ascend/ascend-toolkit/set_env.sh ]; then
    source /usr/local/Ascend/ascend-toolkit/set_env.sh
elif [ -f /usr/local/Ascend/cann-9.2.0/set_env.sh ]; then
    source /usr/local/Ascend/cann-9.2.0/set_env.sh
fi
export ASCEND_HOME_PATH="${{ASCEND_HOME_PATH:-/usr/local/Ascend/cann-9.2.0}}"
export ASCEND_DRIVER_PATH="${{ASCEND_DRIVER_PATH:-/usr/local/Ascend/driver}}"
export LD_LIBRARY_PATH="{libdir}:${{ASCEND_HOME_PATH}}/aarch64-linux/lib64:${{ASCEND_DRIVER_PATH}}/lib64/driver:${{LD_LIBRARY_PATH:-}}"
"""
    if chosen_root:
        env_helper += f'export TILEXR_CCU_HCCL_ROOT_INFO_PATH="{chosen_root}"\n'
    Path(REMOTE_DIR, "env_pr229.sh").write_text(env_helper, encoding="utf-8")

    rc_smi, _, err_smi = run_bash("timeout 20s npu-smi info > build/npu-smi.log", timeout=25)
    res["npu_smi_rc"] = rc_smi
    if rc_smi == 0:
        rc_guard, out_guard, err_guard = run_bash(
            "python3 tests/ccu/ccu_npu_smi_busy_guard.py --log build/npu-smi.log --devices 0,1,2,3,4,5,6,7",
            timeout=15,
        )
        res["npu_idle_8p"] = (rc_guard == 0)
        res["npu_guard_msg"] = (out_guard or err_guard).splitlines()[:12]
    else:
        res["npu_idle_8p"] = False
        res["npu_guard_msg"] = [err_smi[:200]]

    print("===BEGIN===" + json.dumps(res, ensure_ascii=False) + "===END===")


if __name__ == "__main__":
    main()
'''


def find_ssh():
    for c in (
        "C:/Windows/System32/OpenSSH/ssh.exe",
        shutil.which("ssh") or "",
        "C:/Program Files/Git/usr/bin/ssh.exe",
        "/usr/bin/ssh",
    ):
        if c and Path(c).is_file():
            return str(Path(c))
    return "ssh"


def find_key():
    home = Path.home()
    for c in (home / ".ssh" / "npass_id_rsa", Path.cwd() / "npass_id_rsa"):
        if c.is_file():
            return c.as_posix()
    raise FileNotFoundError("~/.ssh/npass_id_rsa not found")


def _rm_readonly(func, path, _):
    import os
    os.chmod(path, 0o700)
    func(path)


def prepare_pr229_tarball(work_dir: Path) -> Path:
    git_bin = shutil.which("git") or "git"
    repo_dir = work_dir / "tilexr_pr229_git"
    if repo_dir.exists():
        shutil.rmtree(repo_dir, onerror=_rm_readonly)
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run([git_bin, "-C", str(repo_dir), "init", "-q"], check=True, timeout=15)
    subprocess.run([git_bin, "-C", str(repo_dir), "config", "core.autocrlf", "false"], check=True, timeout=10)
    subprocess.run([git_bin, "-C", str(repo_dir), "remote", "add", "origin", REPO_URL], check=True, timeout=15)
    subprocess.run(
        [git_bin, "-C", str(repo_dir), "fetch", "--quiet", "--depth", "1", "origin", f"{PR_SHA}:refs/heads/pr-229"],
        check=True,
        timeout=90,
    )
    head = subprocess.check_output([git_bin, "-C", str(repo_dir), "rev-parse", "refs/heads/pr-229"], text=True, timeout=10).strip()
    if head != PR_SHA:
        raise RuntimeError(f"fetched FETCH_HEAD {head} != expected {PR_SHA}")
    tar_path = work_dir / "tilexr-pr229-git.tar.gz"
    with tarfile.open(tar_path, "w:gz") as tf:
        tf.add(repo_dir / ".git", arcname=".git")
    return tar_path


def deploy_and_build_node(host: str, ssh_bin: str, key_path: str, tar_bytes: bytes) -> dict:
    base_ssh = [
        ssh_bin,
        "-i", key_path,
        "-o", "IdentitiesOnly=yes",
        "-o", "BatchMode=yes",
        "-o", "StrictHostKeyChecking=accept-new",
        "-o", "ConnectTimeout=10",
        "-o", "ServerAliveInterval=10",
        "-o", "ServerAliveCountMax=3",
        f"root@{host}",
    ]
    unpack_cmd = (
        f"set -e; rm -rf {REMOTE_DIR}.staging && mkdir -p {REMOTE_DIR}.staging && "
        f"tar -xzf - -C {REMOTE_DIR}.staging && rm -rf {REMOTE_DIR} && mv {REMOTE_DIR}.staging {REMOTE_DIR}"
    )
    up = subprocess.run([*base_ssh, unpack_cmd], input=tar_bytes, capture_output=True, timeout=90)
    if up.returncode != 0:
        err = up.stderr.decode("utf-8", errors="replace").strip()[-300:]
        return {"host": host, "ok": False, "stage": "upload", "rc": up.returncode, "err": err}

    bld = subprocess.run([*base_ssh, "python3 -"], input=REMOTE_BUILD_PY.encode("utf-8"), capture_output=True, timeout=240)
    out = bld.stdout.decode("utf-8", errors="replace")
    err = bld.stderr.decode("utf-8", errors="replace").strip()
    if bld.returncode != 0 or "===BEGIN===" not in out or "===END===" not in out:
        return {"host": host, "ok": False, "stage": "build_exec", "rc": bld.returncode, "err": (err or out)[-500:]}
    payload = json.loads(out.split("===BEGIN===", 1)[1].split("===END===", 1)[0].strip())
    ok = (payload.get("build_rc") == 0 and payload.get("git_head") == PR_SHA)
    return {"host": host, "ok": ok, "remote_dir": REMOTE_DIR, "detail": payload}


def main():
    ssh_bin = find_ssh()
    key_path = find_key()
    work_dir = Path.cwd() / "pr229_stage"
    work_dir.mkdir(parents=True, exist_ok=True)
    tar_path = prepare_pr229_tarball(work_dir)
    tar_bytes = tar_path.read_bytes()

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        futs = {h: pool.submit(deploy_and_build_node, h, ssh_bin, key_path, tar_bytes) for h in HOSTS}
        nodes = [futs[h].result() for h in HOSTS]

    summary = {
        "pr": 229,
        "commit": PR_SHA,
        "tar_size_mb": round(len(tar_bytes) / (1024 * 1024), 2),
        "nodes": nodes,
    }
    if not all(n.get("ok") for n in nodes):
        print(json.dumps(summary, ensure_ascii=False), file=sys.stderr)
        sys.exit(1)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
