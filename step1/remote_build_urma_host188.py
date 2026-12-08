"""Remote CPU build & import verification on .81 for the isolated group4_fast Combine candidate."""

import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import sys
import time

CONFIG = json.loads(pathlib.Path(sys.argv[1]).read_text())
ROOT = pathlib.Path(CONFIG['root'])
SRC = ROOT / 'source'
BASE_TP = pathlib.Path(CONFIG['third_party'])
SHMEM_ROOT = pathlib.Path(CONFIG['sdk'])
BASE_PY = pathlib.Path(CONFIG['python'])
CANN_CANDIDATES = [pathlib.Path(CONFIG['cann'])]


def run_logged(phase, args, cwd=None, env=None, timeout=1200):
    log_path = ROOT / f"{phase}.log"
    t0 = time.monotonic()
    with log_path.open("w", encoding="utf-8") as log:
        p = subprocess.run([str(x) for x in args], cwd=cwd, env=env, stdout=log, stderr=subprocess.STDOUT, timeout=timeout)
    dt = round(time.monotonic() - t0, 1)
    if p.returncode != 0:
        tail = log_path.read_text(encoding="utf-8", errors="replace")[-1200:]
        raise RuntimeError(f"{phase} rc={p.returncode} ({dt}s): {tail}")
    return dt


def pick_cann():
    checked = []
    for cand in CANN_CANDIDATES:
        se = cand / "set_env.sh"
        if not (se.is_file() and (cand / "lib64/libascendcl.so").is_file()):
            checked.append({"path": str(cand), "ok": False, "reason": "missing_files"})
            continue
        cmd = (
            f"source {se} >/dev/null 2>&1; "
            "which bisheng >/dev/null 2>&1 || exit 2; "
            f"{BASE_PY} -c '"
            "import ctypes,json,os; "
            f"l=ctypes.CDLL(\"{cand}/lib64/libascendcl.so\"); "
            "c=ctypes.c_int32(-1); l.aclrtGetDeviceCount.argtypes=[ctypes.POINTER(ctypes.c_int32)]; "
            "rc=l.aclrtGetDeviceCount(ctypes.byref(c)); "
            "l.aclInit.argtypes=[ctypes.c_char_p]; irc=l.aclInit(None); "
            "l.aclrtGetDeviceInfo.argtypes=[ctypes.c_uint32,ctypes.c_int,ctypes.POINTER(ctypes.c_int64)]; "
            "vs=[]; "
            "\nfor i in range(max(0,min(16,c.value))):\n"
            " v=ctypes.c_int64(-1); e=l.aclrtGetDeviceInfo(i,201,ctypes.byref(v)); vs.append(int(v.value) if e==0 else -1)\n"
            "if irc==0: l.aclFinalize()\n"
            "print(json.dumps([int(rc),int(c.value),vs]))'"
        )
        p = subprocess.run(["bash", "--noprofile", "--norc", "-c", cmd], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=30)
        if p.returncode == 0 and p.stdout.strip():
            try:
                rc, cnt, vs = json.loads(p.stdout.splitlines()[-1])
                ok = (rc == 0 and cnt == 16 and vs == [56] * 16)
                checked.append({"path": str(cand), "ok": ok, "cnt": cnt, "v56": vs == [56] * 16})
                if ok:
                    return cand, checked
            except Exception as e:
                checked.append({"path": str(cand), "ok": False, "err": str(e)[:120]})
        else:
            checked.append({"path": str(cand), "ok": False, "rc": p.returncode, "err": p.stderr[-160:]})
    return None, checked


def main():
    state = {"root": str(ROOT), "status": "STARTING", "timings": {}}
    try:
        assert SRC.is_dir(), "missing source dir"
        assert SHMEM_ROOT.is_dir(), "missing frozen A sdk"
        assert BASE_PY.is_file(), "missing base python"
        assert CONFIG['host']=='90.90.93.188'
        assert hashlib.sha256((SHMEM_ROOT/'lib/libshmem.so').read_bytes()).hexdigest()=='2d72cabfe7b7ca37304ccaeee8fafa6f58a08d613c60583d94040610b68d83bb', "Frozen SDK differs from inspected188 library"

        cann, cann_checks = pick_cann()
        state["cann_checks"] = cann_checks
        assert cann is not None, f"no valid CANN with 16x56 AIV: {cann_checks}"
        state["cann"] = str(cann)

        # Populate third-party submodules from local baseline without network.
        tp_dst = SRC / "third-party"
        tp_dst.mkdir(exist_ok=True)
        for name in ("catlass", "deep_jit", "fmt", "shmem"):
            src_sub = BASE_TP / name
            dst_sub = tp_dst / name
            assert src_sub.is_dir(), f"missing third-party/{name}"
            if dst_sub.exists():
                shutil.rmtree(dst_sub)
            shutil.copytree(src_sub, dst_sub, symlinks=True)

        # Capture CANN environment.
        raw_env = subprocess.check_output(
            ["bash", "--noprofile", "--norc", "-c", f"source {cann}/set_env.sh >/dev/null 2>&1; env -0"]
        ).decode("utf-8", errors="surrogateescape")
        env = dict(x.split("=", 1) for x in raw_env.split("\0") if "=" in x)
        env.update(
            SHMEM_ROOT=str(SHMEM_ROOT),
            DEEPEP_NPU_ARCH="Ascend950",
            DEEPEP_BUILD_TYPE="Release",
            DEEPEP_BUILD_MEGAMOE="OFF",
            DEEPEP_BUILD_EP_GMM_FUSED="OFF",
            DEEPEP_LL_REFERENCE_PROFILE="OFF",
            TORCH_DEVICE_BACKEND_AUTOLOAD="0",
            MAX_JOBS="8",
            CMAKE_BUILD_PARALLEL_LEVEL="8",
            PIP_NO_INDEX="1",
            PIP_DISABLE_PIP_VERSION_CHECK="1",
        )
        # Ensure SHMEM_ROOT/lib is on LD_LIBRARY_PATH.
        shmem_lib = str(SHMEM_ROOT / "lib")
        env["LD_LIBRARY_PATH"] = shmem_lib + (":" + env["LD_LIBRARY_PATH"] if env.get("LD_LIBRARY_PATH") else "")

        wheels_dir = ROOT / "wheels"
        wheels_dir.mkdir(exist_ok=True)
        state["timings"]["wheel_s"] = run_logged(
            "wheel",
            [BASE_PY, "-m", "pip", "wheel", "--no-deps", "--no-build-isolation", "--no-cache-dir",
             "--wheel-dir", wheels_dir, "."],
            cwd=SRC, env=env, timeout=1200,
        )
        wheels = sorted(wheels_dir.glob("*.whl"))
        assert len(wheels) == 1, f"expected 1 wheel, got {wheels}"
        wheel = wheels[0]
        state["wheel"] = wheel.name
        state["wheel_sha256"] = hashlib.sha256(wheel.read_bytes()).hexdigest()

        state["timings"]["venv_s"] = run_logged(
            "venv", [BASE_PY, "-m", "venv", "--system-site-packages", ROOT / "runtime"], env=env, timeout=120
        )
        py = ROOT / "runtime/bin/python"
        # The available build interpreter is itself a venv. Preserve its
        # dependency closure in this new task-owned runtime, without changing
        # the donor or installing packages into it.
        base_sites = json.loads(subprocess.check_output([BASE_PY,"-c","import json,site;print(json.dumps(site.getsitepackages()))"],text=True,env=env))
        runtime_site = pathlib.Path(subprocess.check_output([py,"-c","import site;print(site.getsitepackages()[0])"],text=True,env=env).strip())
        (runtime_site/'task_build_dependencies.pth').write_text("\n".join(base_sites)+"\n")
        state["python"] = str(py)
        state["timings"]["install_s"] = run_logged(
            "install",
            [py, "-m", "pip", "install", "--no-index", "--no-deps", "--ignore-installed", wheel],
            env=env, timeout=180,
        )
        state["timings"]["import_s"] = run_logged(
            "cpu-import",
            [py, "-c",
             "import torch, torch_npu, deep_ep; "
             "from deep_ep._native import require_native; "
             "n = require_native('cpu-check'); "
             "assert hasattr(n, 'run_ep16_urma_bench') and hasattr(n, 'inspect_ep16_urma_bench_qps'), 'missing benchmark launch/inspector'; "
             "assert hasattr(n, 'prepare_ep16_urma_bench_buffers') and hasattr(n, 'check_ep16_urma_bench_buffers'), 'missing benchmark payload checks'; "
             "assert not torch.npu.is_initialized(), 'npu initialized in cpu import'; "
             "print('CPU_IMPORT_OK', deep_ep.__file__)"],
            cwd=ROOT, env=env, timeout=60,
        )
        state["status"] = "BUILD_AND_CPU_IMPORT_PASS"
    except Exception as exc:
        state["status"] = "BUILD_FAILED"
        state["error"] = str(exc)[-1200:]

    (ROOT / "build-result.json").write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    compact = {
        "status": state["status"],
        "root": state["root"],
        "cann": state.get("cann"),
        "wheel": state.get("wheel"),
        "wheel_sha256": state.get("wheel_sha256"),
        "python": state.get("python"),
        "timings": state.get("timings"),
    }
    if "error" in state:
        compact["error"] = state["error"][-900:]
    sys.stdout.write(json.dumps(compact, ensure_ascii=True, separators=(",", ":")) + "\n")


if __name__ == "__main__":
    main()
