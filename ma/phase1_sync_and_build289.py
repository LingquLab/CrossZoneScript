#!/usr/bin/env python3
"""Phase 1: read spod topology, inspect repos, sync 4 exact PR commits, build PR #289 OFF/ON."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time

SCRIPT_DIR = str(Path(__file__).resolve().parent)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import modelarts_workers  # noqa: E402

EXTRA_KEY_DIR = Path(r"D:\work\盘古训练关键问题\pem")
WIN_USER = "l00826879"
JOB_NAME = "ma-job-a9d147ce-9c23-4b7c-b9de-6c8f9058cc22"
RUN_DIR = f"/mnt/sfsturbo/tilexr/workspaces/{WIN_USER}/runs/20261229_155616_{JOB_NAME}"
REPOS_DIR = f"/mnt/sfsturbo/tilexr/workspaces/{WIN_USER}/repos"
BARE_REPO_REMOTE = f"{REPOS_DIR}/tilexr-verify-20261229.git"
VERIFY_ROOT = f"{REPOS_DIR}/verify-20261229"
LOCAL_TMP_ROOT = f"/tmp/tilexr/{WIN_USER}/{JOB_NAME}"
LOG_DIR = f"{RUN_DIR}/nodes/worker-0/logs"
REPO_URL = "https://github.com/LingquLab/TileXR.git"

EXPECTED_COMMITS = {
    "pr289": ("perf/urma-alltoall-8p-fullmesh", "8b28176d2b12b733ac76128990a09d0fd28cb413"),
    "pr290": ("perf/a5-alltoall-64p-zerocopy-server-ring", "fd946429e7aac143933b5fb29827b528667ddc5c"),
    "pr294": ("perf/a5-alltoall-dualdomain", "c0806c15ca35e71b221f212611772fd0590e7e6a"),
    "pr297": ("perf/a5-alltoall-zerocopy-bal64", "f1532754038ca44b167349ee58a44a9fb1bd5d44"),
}

JOB_TEXT = """作业ID
a9d147ce-9c23-4b7c-b9de-6c8f9058cc22
SSH 远程开发
密钥对public_huabei3_fp8
ssh://root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com:31634
工作目录
/home/ma-user/modelarts/user-job-dir
实例数
16
计算节点信息
worker-0: 12.16.30.254
worker-1: 12.16.32.244
worker-2: 12.16.35.252
worker-3: 12.16.47.4
worker-4: 12.16.12.94
worker-5: 12.16.50.86
worker-6: 12.16.61.210
worker-7: 12.16.62.207
worker-8: 12.16.4.96
worker-9: 12.16.4.216
worker-10: 12.16.46.162
worker-11: 12.16.55.211
worker-12: 12.16.29.193
worker-13: 12.16.19.194
worker-14: 12.16.21.62
worker-15: 12.16.21.155
"""

CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

REMOTE_BUILD_SH = r"""set -euo pipefail
source /usr/local/Ascend/cann-9.2.2/set_env.sh
export TILEXR_SOC_NAME=ascend950
export ASCEND_HOME_PATH=/usr/local/Ascend/cann-9.2.2
export ASCEND_DRIVER_PATH="${ASCEND_DRIVER_PATH:-/usr/local/Ascend/driver}"
if [ ! -r "${ASCEND_DRIVER_PATH}/kernel/inc" ] && [ -d "${ASCEND_HOME_PATH}/aarch64-linux/include/driver" ]; then
  mkdir -p "${SHIM_DIR}/kernel" "${SHIM_DIR}/lib64"
  ln -sfn "${ASCEND_HOME_PATH}/aarch64-linux/include/driver" "${SHIM_DIR}/kernel/inc"
  ln -sfn "${ASCEND_DRIVER_PATH}/lib64/driver" "${SHIM_DIR}/lib64/driver"
  if [ -d "${ASCEND_DRIVER_PATH}/lib64/common" ]; then
    ln -sfn "${ASCEND_DRIVER_PATH}/lib64/common" "${SHIM_DIR}/lib64/common"
  fi
  export ASCEND_DRIVER_PATH="${SHIM_DIR}"
fi
cmake -S "${SRC_DIR}" -B "${BDIR}" -GNinja -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_INSTALL_PREFIX="${STAGE_INSTALL}" -DCMAKE_INSTALL_LIBDIR=lib \
  -DTILEXR_DIAGNOSTICS_SOC_TYPE=ascend950 \
  -DTILEXR_COLLECTIVES_SOC_TYPE=ascend950 \
  -DTILEXR_BUILD_COLLECTIVES=ON -DTILEXR_BUILD_TESTS=ON \
  -DTILEXR_BUILD_UNITEST=OFF -DTILEXR_BUILD_EP=OFF -DBUILD_TESTING=OFF \
  -DTILEXR_COLLECTIVES_ENABLE_PROFILING="${PROF_FLAG}" \
  -DASCEND_HOME_PATH="${ASCEND_HOME_PATH}" -DASCEND_DRIVER_PATH="${ASCEND_DRIVER_PATH}"
cmake --build "${BDIR}" -j 64
cmake --install "${BDIR}"
mkdir -p "${STAGE_INSTALL}/bin"
for bin_name in tilexr_collective_perf test_tilexr_collectives_correctness; do
  if [ -x "${BDIR}/tests/collectives/${bin_name}" ]; then
    cp -f "${BDIR}/tests/collectives/${bin_name}" "${STAGE_INSTALL}/bin/${bin_name}"
  else
    echo "MISSING_BIN=${bin_name}" >&2
    exit 2
  fi
done
for req in \
  "${STAGE_INSTALL}/lib/libtile-comm.so" \
  "${STAGE_INSTALL}/lib/libtilexr-collectives.so" \
  "${STAGE_INSTALL}/lib/tilexr/kernels/tilexr_alltoall_fullmesh_a5_kernel.o" \
  "${STAGE_INSTALL}/lib/tilexr/kernels/tilexr_alltoall_a5_kernel.o" \
  "${STAGE_INSTALL}/bin/tilexr_collective_perf"; do
  test -f "${req}" || { echo "MISSING_ARTIFACT=${req}" >&2; exit 3; }
done
rm -rf "${FINAL_TMP}" "${FINAL_INSTALL}.old"
cp -a "${STAGE_INSTALL}" "${FINAL_TMP}"
if [ -d "${FINAL_INSTALL}" ]; then mv "${FINAL_INSTALL}" "${FINAL_INSTALL}.old"; fi
mv "${FINAL_TMP}" "${FINAL_INSTALL}"
rm -rf "${FINAL_INSTALL}.old"
"""

REMOTE_BUILD_PY = r"""import os, shutil, subprocess, time

bare_repo = CFG["bare_repo"]
src_dir = CFG["src_dir"]
build_root = CFG["build_root"]
log_dir = CFG["log_dir"]
verify_root = CFG["verify_root"]
sha = CFG["sha"]
shim_dir = CFG["shim_dir"]
build_sh = CFG["build_sh"]

os.makedirs(build_root, exist_ok=True)
os.makedirs(log_dir, exist_ok=True)
os.makedirs(verify_root, exist_ok=True)

if os.path.exists(src_dir):
    shutil.rmtree(src_dir)
subprocess.run(["git", "clone", "--shared", "--no-checkout", bare_repo, src_dir], check=True)
subprocess.run(["git", "-C", src_dir, "checkout", "--detach", sha], check=True)
head = subprocess.check_output(["git", "-C", src_dir, "rev-parse", "HEAD"], text=True).strip()
if head != sha:
    raise RuntimeError("HEAD mismatch: " + head + " != " + sha)

results = {}
for mode, prof_flag in (("off", "OFF"), ("on", "ON")):
    t0 = time.monotonic()
    bdir = os.path.join(build_root, "pr289-build-" + mode)
    stage_install = os.path.join(build_root, "pr289-install-" + mode)
    final_dir = os.path.join(verify_root, "pr289-" + mode)
    final_install = os.path.join(final_dir, "install")
    final_tmp = final_install + ".tmp"
    log_path = os.path.join(log_dir, "build_pr289_" + mode + ".log")
    if os.path.exists(bdir):
        shutil.rmtree(bdir)
    if os.path.exists(stage_install):
        shutil.rmtree(stage_install)
    os.makedirs(final_dir, exist_ok=True)

    env = dict(os.environ)
    env.update({
        "SRC_DIR": src_dir,
        "BDIR": bdir,
        "STAGE_INSTALL": stage_install,
        "FINAL_INSTALL": final_install,
        "FINAL_TMP": final_tmp,
        "SHIM_DIR": shim_dir,
        "PROF_FLAG": prof_flag,
    })
    with open(log_path, "w", encoding="utf-8") as lf:
        proc = subprocess.run(["bash", "-lc", build_sh], env=env, stdout=lf, stderr=subprocess.STDOUT, timeout=240)
    elapsed = round(time.monotonic() - t0, 2)
    if proc.returncode != 0:
        with open(log_path, "r", encoding="utf-8", errors="replace") as lf:
            tail = lf.read().splitlines()[-15:]
        results[mode] = {"ok": False, "rc": proc.returncode, "elapsed_s": elapsed, "log_tail": tail}
        print("__MA_JSON__" + json.dumps({"ok": False, "head": head, "builds": results}, ensure_ascii=False))
        raise SystemExit(0)
    results[mode] = {"ok": True, "rc": 0, "elapsed_s": elapsed, "install": final_install, "log": log_path}

print("__MA_JSON__" + json.dumps({"ok": True, "head": head, "builds": results}, ensure_ascii=False))
"""


def _clean(value: object, limit: int = 300, key_file: Path | None = None) -> str:
    text = str(value or "")
    scrubs: list[str] = [str(EXTRA_KEY_DIR), str(EXTRA_KEY_DIR).replace("\\", "/")]
    if key_file is not None:
        scrubs.extend([str(key_file), str(key_file).replace("\\", "/"), key_file.name])
    for needle in scrubs:
        if needle:
            text = text.replace(needle, "<key>")
    text = CTRL_RE.sub(" ", text).replace("\r\n", "\n").replace("\r", "\n")
    return text.strip()[:limit]


def _find_key(key_name: str) -> Path | None:
    search_dirs: list[Path] = [EXTRA_KEY_DIR, Path.home() / ".ssh"]
    up = os.environ.get("USERPROFILE")
    if up:
        alt = Path(up) / ".ssh"
        if alt not in search_dirs:
            search_dirs.append(alt)
    found = modelarts_workers.find_private_key(key_name, search_dirs)
    if found is not None:
        return found
    if not EXTRA_KEY_DIR.is_dir():
        return None
    files = [p for p in sorted(EXTRA_KEY_DIR.iterdir()) if p.is_file() and not p.name.lower().endswith(".pub")]
    pems = [p for p in files if p.name.lower().endswith(".pem")]
    for p in files:
        ln = p.name.lower()
        if "huabei3" in ln and "fp8" in ln:
            return p
    for p in files:
        if "huabei3" in p.name.lower():
            return p
    if len(pems) == 1:
        return pems[0]
    return None


def _parse_npu_busy(output: str) -> int:
    in_proc = False
    count = 0
    for raw in output.splitlines():
        line = raw.strip()
        if "Process id" in line:
            in_proc = True
            continue
        if in_proc and line.startswith("|") and not line.startswith("|=") and not line.startswith("+"):
            toks = line.strip("|").split()
            if len(toks) >= 3 and any(t.isdigit() for t in toks[:2]):
                count += 1
    return count


def _emit_ok(payload: dict) -> int:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    return 0


def _emit_err(payload: dict) -> int:
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    if len(raw.encode("utf-8")) > 2400:
        raw = raw.encode("utf-8")[:2400].decode("utf-8", errors="ignore")
    sys.stderr.write(raw + "\n")
    sys.stderr.flush()
    return 1


def _remote_bare_repo_matches(entry: dict, key_file: Path) -> tuple[bool, dict[str, str]]:
    expected_map = {alias: expected for alias, (_, expected) in EXPECTED_COMMITS.items()}
    check_py = (
        "import json, os, subprocess\n"
        f"repo = {BARE_REPO_REMOTE!r}\n"
        f"expected = {expected_map!r}\n"
        "actual = {}\n"
        "ok = os.path.isdir(repo)\n"
        "if ok:\n"
        "    for alias, exp in expected.items():\n"
        "        p = subprocess.run(['git', '-C', repo, 'rev-parse', 'refs/heads/' + alias], capture_output=True, text=True)\n"
        "        val = p.stdout.strip() if p.returncode == 0 else ''\n"
        "        actual[alias] = val\n"
        "        if val != exp:\n"
        "            ok = False\n"
        "print('__MA_JSON__' + json.dumps({'ok': ok, 'actual': actual}))\n"
    )
    res = modelarts_workers.run_entry_python(entry, key_file, check_py, timeout=30)
    return bool(res.get("ok")), res.get("actual") or {}


def _sync_bare_repo(entry: dict, key_file: Path) -> tuple[dict[str, str], int, bool]:
    already_ok, existing_shas = _remote_bare_repo_matches(entry, key_file)
    if already_ok:
        return existing_shas, 0, True

    git_bin = shutil.which("git")
    if not git_bin:
        raise RuntimeError("git not found on green")
    bare_dir = Path.cwd() / ".tilexr-verify.git"
    if not (bare_dir / "HEAD").is_file():
        bare_dir.mkdir(parents=True, exist_ok=True)
        subprocess.run([git_bin, "init", "--bare", str(bare_dir)], check=True, capture_output=True, text=True, timeout=30)

    refspecs = [f"+refs/heads/{branch}:refs/heads/{alias}" for alias, (branch, _) in EXPECTED_COMMITS.items()]
    subprocess.run(
        [git_bin, "-C", str(bare_dir), "fetch", "--depth=1", "--force", REPO_URL, *refspecs],
        check=True,
        capture_output=True,
        text=True,
        timeout=180,
    )

    local_shas: dict[str, str] = {}
    for alias, (branch, expected) in EXPECTED_COMMITS.items():
        actual = subprocess.check_output(
            [git_bin, "-C", str(bare_dir), "rev-parse", f"refs/heads/{alias}"],
            text=True,
            timeout=15,
        ).strip()
        if actual != expected:
            raise RuntimeError(f"SHA mismatch for {alias} ({branch}): expected {expected}, got {actual}")
        local_shas[alias] = actual

    ssh_bin = modelarts_workers.find_openssh_tool("ssh") or "ssh"
    with tempfile.TemporaryDirectory(prefix="txr-sync-") as td:
        archive = Path(td) / "tilexr-verify.tar.gz"
        with tarfile.open(archive, "w:gz") as tf:
            tf.add(bare_dir, arcname="tilexr-verify-20261229.git")
        archive_bytes = archive.stat().st_size

        tmp_dest = f"{BARE_REPO_REMOTE}.tmp.{os.getpid()}"
        verify_cmds = " && ".join(
            f'test "$(git -C {tmp_dest} rev-parse refs/heads/{alias})" = "{expected}"'
            for alias, (_, expected) in EXPECTED_COMMITS.items()
        )
        unpack_cmd = (
            f"set -eu; mkdir -p {REPOS_DIR}; rm -rf {tmp_dest}; mkdir -p {tmp_dest}; "
            f"tar -xzf - -C {tmp_dest} --strip-components=1; "
            f"{verify_cmds}; "
            f"rm -rf {BARE_REPO_REMOTE}.old; "
            f"if [ -d {BARE_REPO_REMOTE} ]; then mv {BARE_REPO_REMOTE} {BARE_REPO_REMOTE}.old; fi; "
            f"mv {tmp_dest} {BARE_REPO_REMOTE}; rm -rf {BARE_REPO_REMOTE}.old; "
            "echo __MA_REPO_OK__"
        )
        with open(archive, "rb") as fin:
            proc = subprocess.run(
                [ssh_bin, *modelarts_workers.entry_ssh_base_opts(key_file, entry["port"]), f"{entry['user']}@{entry['host']}", unpack_cmd],
                stdin=fin,
                capture_output=True,
                timeout=180,
            )
        if proc.returncode != 0 or b"__MA_REPO_OK__" not in proc.stdout:
            err_tail = _clean(proc.stderr.decode("utf-8", errors="replace")[-300:], 300, key_file)
            raise RuntimeError(f"bare repo upload failed rc={proc.returncode}: {err_tail}")
    return local_shas, archive_bytes, False


def main() -> int:
    started = time.monotonic()
    parsed = modelarts_workers.parse_job_text(JOB_TEXT)
    key_file = _find_key(parsed.get("key_pair") or "")
    if key_file is None:
        return _emit_err({"ok": False, "stage": "find_key", "error": "private_key_not_found"})

    # 1. Read-only spod-info + occupancy check across all 16 workers
    spod_cmd = (
        "echo __SPOD__; npu-smi info -t spod-info -i 0 2>&1 | head -n 20 || true; "
        "echo __NPUSMI__; npu-smi info 2>&1 || true"
    )
    try:
        sres = modelarts_workers.run_remote(
            parsed=parsed,
            key_file=key_file,
            port_range=(30000, 30200),
            fallback_end=31000,
            exec_cmd=spod_cmd,
            selected_workers=None,
            timeout=90,
        )
    except Exception as exc:
        return _emit_err({"ok": False, "stage": "spod_topology", "error": f"{type(exc).__name__}: {_clean(exc, 300, key_file)}"})

    spod_topology = []
    for w in sres.get("workers") or []:
        out = w.get("stdout") or ""
        spod_lines = []
        smi_lines = []
        mode = ""
        for ln in out.splitlines():
            if ln == "__SPOD__":
                mode = "spod"
            elif ln == "__NPUSMI__":
                mode = "smi"
            elif mode == "spod":
                s = ln.strip()
                if s and any(k in s.lower() for k in ("super", "server", "chassis", "pod", "size", "index", "id", "error", "not support")):
                    spod_lines.append(s[:100])
            elif mode == "smi":
                smi_lines.append(ln)
        spod_topology.append({
            "name": w.get("name"),
            "ok": bool(w.get("ok")),
            "npu_proc_count": _parse_npu_busy("\n".join(smi_lines)),
            "spod": spod_lines[:8],
        })

    # 2. Read-only inspect of existing repos directory on worker-0
    inspect_cmd = (
        f"echo __LS__; ls -la {REPOS_DIR} 2>/dev/null | head -n 30 || true; "
        f"echo __A5H__; if [ -f {REPOS_DIR}/a5_clock_multi.cpp ]; then grep -n -E 'argc|argv|--|Usage|TILEXR_' {REPOS_DIR}/a5_clock_multi.cpp | head -n 40; fi; "
        f"echo __ZCSUB__; ls -1 {REPOS_DIR}/zc_sub_v2 {REPOS_DIR}/zc_multi_v3 2>/dev/null | head -n 30 || true"
    )
    try:
        ires = modelarts_workers.run_remote(
            parsed=parsed,
            key_file=key_file,
            port_range=(30000, 30200),
            fallback_end=31000,
            exec_cmd=inspect_cmd,
            selected_workers=["worker-0"],
            timeout=60,
        )
    except Exception as exc:
        return _emit_err({"ok": False, "stage": "repos_inspect", "error": f"{type(exc).__name__}: {_clean(exc, 300, key_file)}"})

    repos_inspect: dict[str, list[str]] = {}
    cur = "misc"
    if ires.get("workers"):
        for ln in (ires["workers"][0].get("stdout") or "").splitlines():
            if ln in ("__LS__", "__A5H__", "__ZCSUB__"):
                cur = ln.strip("_").lower()
                repos_inspect[cur] = []
            else:
                repos_inspect.setdefault(cur, []).append(ln[:160])

    # 3. Sync 4 exact PR commits from green to worker-0 (skip if already matching)
    try:
        local_shas, archive_bytes, sync_reused = _sync_bare_repo(parsed["entry"], key_file)
    except Exception as exc:
        return _emit_err({"ok": False, "stage": "git_sync", "error": f"{type(exc).__name__}: {_clean(exc, 400, key_file)}"})

    # 4. Build PR #289 (8b28176d) OFF and ON on worker-0
    cfg = {
        "bare_repo": BARE_REPO_REMOTE,
        "src_dir": LOCAL_TMP_ROOT + "/build/pr289-src",
        "build_root": LOCAL_TMP_ROOT + "/build",
        "log_dir": LOG_DIR,
        "verify_root": VERIFY_ROOT,
        "sha": EXPECTED_COMMITS["pr289"][1],
        "shim_dir": LOCAL_TMP_ROOT + "/driver-shim",
        "build_sh": REMOTE_BUILD_SH,
    }
    build_script = f"import json\nCFG = json.loads({json.dumps(json.dumps(cfg))})\n" + REMOTE_BUILD_PY
    try:
        bres = modelarts_workers.run_entry_python(parsed["entry"], key_file, build_script, timeout=360)
    except Exception as exc:
        return _emit_err({"ok": False, "stage": "build_pr289", "error": f"{type(exc).__name__}: {_clean(exc, 400, key_file)}"})

    builds = bres.get("builds") or {}
    payload = {
        "ok": bool(bres.get("ok")),
        "elapsed_s": round(time.monotonic() - started, 2),
        "git_sync_reused": sync_reused,
        "git_sync_shas": local_shas,
        "git_archive_bytes": archive_bytes,
        "pr289_head": bres.get("head"),
        "pr289_build_off": builds.get("off"),
        "pr289_build_on": builds.get("on"),
        "repos_inspect": repos_inspect,
        "spod_topology": spod_topology,
    }
    if not payload["ok"]:
        err_payload = {
            "ok": False,
            "stage": "build_pr289",
            "git_sync_reused": sync_reused,
            "git_sync_shas": local_shas,
            "pr289_build_off": builds.get("off"),
            "pr289_build_on": builds.get("on"),
        }
        return _emit_err(err_payload)
    return _emit_ok(payload)


if __name__ == "__main__":
    raise SystemExit(main())
