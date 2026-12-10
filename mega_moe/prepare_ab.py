#!/usr/bin/env python3
"""Bundle base + candidate + submodules on green host, stream into deepep_test_ep64_94, and package both builds (CPU-only)."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import io
import json
from pathlib import Path
import subprocess
import tarfile
import time

from ssh_util import PodSSH

BASE_REV = "501ed15b12bf1fcaf4adbf1fccb9d38f9fc9293e"
CAND_REV = "30127dd3e0fb41d086d8efe71242bfda51ea3731"
DEEPJIT_REV = "18fe520b0473fc45d32d2f0e86923da707de19ab"
MAGIC_ENUM_REV = "b233b96e49d371bad00300f59b5ba581100b8745"

FORK_URL = "https://github.com/WUHUastronaut/DeepGEMM-Ascend-public.git"
DEEPJIT_URL = "https://github.com/deepseek-ai/DeepJIT.git"
MAGIC_ENUM_URL = "https://github.com/Neargye/magic_enum.git"

CONTAINER = "deepep_test_ep64_94"
REMOTE_ROOT = "/workspace/codex-8767a12a-mte-ab"


def run_git(args, cwd=None, timeout=180):
    res = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=timeout)
    if res.returncode != 0:
        raise RuntimeError(f"git {' '.join(args[:4])} failed ({res.returncode}): {res.stderr[-500:]}")
    return res.stdout.strip()


def ensure_repo_bundle(cache_dir, name, url, refs_to_fetch, bundle_refs, verify_shas):
    repo_dir = cache_dir / f"{name}.git"
    bundle_path = cache_dir / f"{name}.bundle"
    if not repo_dir.is_dir():
        run_git(["init", "--bare", str(repo_dir)])
    # Check if all SHAs already present
    need_fetch = False
    for sha in verify_shas:
        chk = subprocess.run(["git", "-C", str(repo_dir), "cat-file", "-e", f"{sha}^{{commit}}"], capture_output=True)
        if chk.returncode != 0:
            need_fetch = True
            break
    if need_fetch:
        for ref in refs_to_fetch:
            try:
                run_git(["-C", str(repo_dir), "fetch", "--no-tags", url, ref], timeout=240)
            except RuntimeError:
                run_git(["-C", str(repo_dir), "fetch", "--no-tags", url, "+refs/heads/*:refs/heads/*"], timeout=240)
    for sha in verify_shas:
        run_git(["-C", str(repo_dir), "cat-file", "-e", f"{sha}^{{commit}}"])
    # Create named refs for bundling
    for refname, target in bundle_refs.items():
        run_git(["-C", str(repo_dir), "update-ref", refname, target])
    run_git(["-C", str(repo_dir), "bundle", "create", str(bundle_path), *bundle_refs.keys()])
    return bundle_path


REMOTE_BUILD = r"""
import hashlib, json, os, pathlib, shlex, subprocess, sys, time

ROOT = pathlib.Path('/workspace/codex-8767a12a-mte-ab')
BASE_REV = '501ed15b12bf1fcaf4adbf1fccb9d38f9fc9293e'
CAND_REV = '30127dd3e0fb41d086d8efe71242bfda51ea3731'
DEEPJIT_REV = '18fe520b0473fc45d32d2f0e86923da707de19ab'
MAGIC_ENUM_REV = 'b233b96e49d371bad00300f59b5ba581100b8745'

def sh(cmd, cwd=None, timeout=600):
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    if p.returncode != 0:
        raise RuntimeError(f'cmd failed ({p.returncode}): {cmd[:4]} :: {(p.stdout + p.stderr)[-1200:]}')
    return p.stdout

bundles = ROOT / 'bundles'
repo = ROOT / 'repo'
if not (repo / '.git').is_dir():
    sh(['git', 'init', str(repo)])
sh(['git', '-C', str(repo), 'fetch', str(bundles / 'deepgemm.bundle'), 'refs/heads/*:refs/heads/*'])
sh(['git', '-C', str(repo), 'cat-file', '-e', BASE_REV + '^{commit}'])
sh(['git', '-C', str(repo), 'cat-file', '-e', CAND_REV + '^{commit}'])

# Unbundle submodules into bare local mirrors
sub_mirrors = {}
for name, bfile, rev in (
    ('deep-jit', 'deepjit.bundle', DEEPJIT_REV),
    ('magic_enum', 'magic_enum.bundle', MAGIC_ENUM_REV),
):
    m = ROOT / 'mirrors' / name
    m.parent.mkdir(parents=True, exist_ok=True)
    if not (m / 'HEAD').is_file():
        sh(['git', 'init', '--bare', str(m)])
    sh(['git', '-C', str(m), 'fetch', str(bundles / bfile), 'refs/heads/*:refs/heads/*'])
    sh(['git', '-C', str(m), 'cat-file', '-e', rev + '^{commit}'])
    sub_mirrors[name] = m

builds = []
for label, rev in (('base', BASE_REV), ('candidate', CAND_REV)):
    wt = ROOT / label
    if wt.exists():
        head = subprocess.run(['git', '-C', str(wt), 'rev-parse', 'HEAD'], capture_output=True, text=True)
        if head.returncode != 0 or head.stdout.strip() != rev:
            sh(['git', '-C', str(wt), 'checkout', '--detach', rev])
    else:
        sh(['git', '-C', str(repo), 'worktree', 'add', '--detach', str(wt), rev])
    actual = sh(['git', '-C', str(wt), 'rev-parse', 'HEAD']).strip()
    assert actual == rev, f'{label} head mismatch: {actual}'

    # Populate submodule git dirs from local mirrors so package_megamoe_run.sh is 100% offline
    for sub_rel, mname, srev in (
        ('third-party/deep-jit', 'deep-jit', DEEPJIT_REV),
        ('third-party/magic_enum', 'magic_enum', MAGIC_ENUM_REV),
    ):
        sdir = wt / sub_rel
        if not (sdir / '.git').exists():
            if sdir.exists() and not any(sdir.iterdir()):
                sdir.rmdir()
            sh(['git', 'clone', str(sub_mirrors[mname]), str(sdir)])
        sh(['git', '-C', str(sdir), 'checkout', '--detach', srev])

    cache = wt / '.megamoe-runs' / 'code'
    t0 = time.monotonic()
    cmd = (
        'source /opt/deepgemm-ep64/etc/worker-env.sh && '
        + shlex.join(['bash', str(wt / 'scripts/package_megamoe_run.sh'), str(wt), rev, '$EP64_PYTHON', str(cache)])
    )
    # Expand $EP64_PYTHON in bash properly
    cmd = (
        'source /opt/deepgemm-ep64/etc/worker-env.sh && '
        f'bash {shlex.quote(str(wt / "scripts/package_megamoe_run.sh"))} '
        f'{shlex.quote(str(wt))} {shlex.quote(rev)} "$EP64_PYTHON" {shlex.quote(str(cache))}'
    )
    out = sh(['bash', '-lc', cmd], timeout=600)
    snap = pathlib.Path(out.strip().splitlines()[-1])
    assert snap.is_dir() and pathlib.Path(str(snap) + '.tar.gz').is_file()
    libs = list((snap / 'deep_gemm').glob('_C*.so'))
    assert len(libs) == 1
    builds.append({
        'variant': label,
        'revision': rev,
        'snapshot': str(snap),
        'native_sha256': hashlib.sha256(libs[0].read_bytes()).hexdigest()[:16],
        'package_seconds': round(time.monotonic() - t0, 2),
    })

# Check if deep_ep / tilelang are available for reference correctness checks, and run CPU policy test
probe_cmd = (
    'source /opt/deepgemm-ep64/etc/worker-env.sh && '
    '"$EP64_PYTHON" -c "import importlib.util, json; '
    'print(json.dumps({m: bool(importlib.util.find_spec(m)) for m in (\'deep_ep\', \'tilelang\', \'torch\', \'torch_npu\')}))"'
)
mods = json.loads(sh(['bash', '-lc', probe_cmd]).strip().splitlines()[-1])

cpu_cmd = (
    'source /opt/deepgemm-ep64/etc/worker-env.sh && '
    f'cd {shlex.quote(str(ROOT / "candidate"))} && '
    '"$EP64_PYTHON" -m unittest discover -s tests -p "test_pod_union_flash_policy_cpu.py"'
)
cpu_out = sh(['bash', '-lc', cpu_cmd])

print(json.dumps({
    'status': 'PASS',
    'npu_work_started': False,
    'builds': builds,
    'python_modules': mods,
    'cpu_policy_test': 'OK',
}))
"""


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    args = json.loads(Path(parser.parse_args().args_file).read_text(encoding="utf-8"))

    t0 = time.monotonic()
    cache_dir = Path.cwd() / "pod94-git-cache"
    cache_dir.mkdir(parents=True, exist_ok=True)

    b_dg = ensure_repo_bundle(
        cache_dir,
        "deepgemm",
        FORK_URL,
        ["+refs/heads/feat/small-bs-mte-combine:refs/heads/feat_cand"],
        {"refs/heads/feat_cand": CAND_REV, "refs/heads/base_main": BASE_REV},
        [BASE_REV, CAND_REV],
    )
    b_dj = ensure_repo_bundle(
        cache_dir,
        "deepjit",
        DEEPJIT_URL,
        [DEEPJIT_REV],
        {"refs/heads/pinned": DEEPJIT_REV},
        [DEEPJIT_REV],
    )
    b_me = ensure_repo_bundle(
        cache_dir,
        "magic_enum",
        MAGIC_ENUM_URL,
        [MAGIC_ENUM_REV],
        {"refs/heads/pinned": MAGIC_ENUM_REV},
        [MAGIC_ENUM_REV],
    )

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        tf.add(b_dg, arcname="deepgemm.bundle")
        tf.add(b_dj, arcname="deepjit.bundle")
        tf.add(b_me, arcname="magic_enum.bundle")
    tar_bytes = buf.getvalue()

    ssh = PodSSH(target_host=args.get("controller", "141.61.94.99"))
    upload_cmd = (
        f"docker exec -i {CONTAINER} bash -lc "
        f"'mkdir -p {REMOTE_ROOT}/bundles && tar -xzf - -C {REMOTE_ROOT}/bundles'"
    )
    up = ssh.run_cmd_bytes(0, upload_cmd, stdin_bytes=tar_bytes, timeout=240)
    if not up.get("ok"):
        print(json.dumps({"status": "FAIL", "stage": "upload", "detail": up}))
        return 1

    # Run REMOTE_BUILD inside container on node 0
    host_driver = (
        "import json, subprocess, sys\n"
        f"script = {REMOTE_BUILD!r}\n"
        f"p = subprocess.run(['docker', 'exec', {CONTAINER!r}, '/usr/bin/python3', '-c', script], "
        "capture_output=True, text=True, timeout=1100)\n"
        "if p.returncode != 0:\n"
        "    print(json.dumps({'status': 'FAIL', 'stage': 'container_build', 'rc': p.returncode, "
        "'stdout_tail': p.stdout[-1500:], 'stderr_tail': p.stderr[-1500:]}))\n"
        "    sys.exit(1)\n"
        "print(p.stdout)\n"
    )
    res = ssh.run_python(0, host_driver, timeout=1150)
    if not res.get("ok"):
        print(json.dumps({
            "status": "FAIL",
            "stage": "remote_build",
            "stdout": res.get("stdout", "")[-1500:],
            "stderr": res.get("stderr", "")[-1500:],
        }))
        return 0

    report = json.loads(res["stdout"])
    report["bundle_tar_mib"] = round(len(tar_bytes) / (1 << 20), 2)
    report["total_wall_seconds"] = round(time.monotonic() - t0, 2)
    # Also attach current 64-card occupancy snapshot (read-only)
    occ_py = (
        "import json, re, subprocess\n"
        "from concurrent.futures import ThreadPoolExecutor\n"
        "def chk(d):\n"
        "    p = subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(d)], capture_output=True, text=True, timeout=10)\n"
        "    if p.returncode != 0: return 'unknown'\n"
        "    if re.search(r'Process id\\s*:\\s*(\\d+)', p.stdout, re.I): return 'busy'\n"
        "    return 'idle' if 'No process in device.' in p.stdout else 'unknown'\n"
        "with ThreadPoolExecutor(max_workers=8) as pool:\n"
        "    print(json.dumps(list(pool.map(chk, range(8)))))\n"
    )
    def probe_occ(i):
        r = ssh.run_python(i, occ_py, timeout=30)
        return json.loads(r["stdout"]) if r.get("ok") else ["unknown"] * 8
    with ThreadPoolExecutor(max_workers=8) as pool:
        all_cards = list(pool.map(probe_occ, range(8)))
    report["occupancy"] = dict(Counter(c for row in all_cards for c in row))
    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
