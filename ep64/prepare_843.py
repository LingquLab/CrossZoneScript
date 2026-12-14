"""Fetch the exact candidate on the green PC and inspect existing build tools."""
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess

REV = "8437522b3f29e1883c97861ee0c14990bb8da20a"
ROOT = Path.cwd() / "ep64-843-preparation"
ROOT.mkdir(exist_ok=True)
GIT = shutil.which("git")
NATIVE = Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32/OpenSSH/ssh.exe"
SSH = str(NATIVE) if NATIVE.is_file() else shutil.which("ssh")
assert GIT and SSH, "Git or OpenSSH unavailable"
ENV = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="Never")


def git(args, label, timeout=120):
    p = subprocess.run([GIT, "-c", "credential.interactive=never", *args],
                       capture_output=True, timeout=timeout, env=ENV)
    (ROOT / (label + ".stdout")).write_bytes(p.stdout)
    (ROOT / (label + ".stderr")).write_bytes(p.stderr)
    assert p.returncode == 0, "Candidate Git operation failed: " + label
    return p.stdout.decode("utf-8", errors="replace").strip()


PROBE = r'''
import glob,hashlib,json,os,subprocess
from pathlib import Path
patterns=['/usr/bin/g++*','/opt/*/bin/g++','/opt/*/*/bin/g++','/usr/local/*/bin/g++','/usr/local/*/*/bin/g++','/workspace/*/bin/g++']
tools=sorted({p for pattern in patterns for p in glob.glob(pattern) if os.access(p,os.X_OK)})
compilers=[]
for p in tools[:20]:
 try:
  v=subprocess.run([p,'--version'],capture_output=True,text=True,timeout=5)
  q=subprocess.run([p,'-std=c++20','-x','c++','-fsyntax-only','-include','format','/dev/null'],capture_output=True,text=True,timeout=10)
  compilers.append(dict(path=p,version=v.stdout.splitlines()[0] if v.stdout else None,has_format=q.returncode==0))
 except (OSError,subprocess.TimeoutExpired):compilers.append(dict(path=p,probe_failed=True))
sdk=Path(os.environ.get('ASCEND_HOME_PATH','/usr/local/Ascend/cann-9.3.0'))
files=[*sdk.glob('lib64/libhccl*.so'),*sdk.glob('lib64/libhcomm.so'),*sdk.glob('aarch64-linux/devlib/device/libccl_kernel.so')]
libraries={str(p.relative_to(sdk)):hashlib.sha256(p.read_bytes()).hexdigest() for p in files if p.is_file()}
print(json.dumps(dict(compilers=compilers,sdk=str(sdk.resolve()),communication_libraries=libraries,workspace_free_bytes=__import__('shutil').disk_usage('/workspace').free)))
'''


def inspect(n):
    alias = "ep64-" + str(n)
    command = "docker exec deepep_test python3 -c " + shlex.quote(PROBE)
    try:
        p = subprocess.run([SSH, "-T", "-o", "BatchMode=yes", "-o", "PasswordAuthentication=no",
                            "-o", "ConnectTimeout=10", alias, command],
                           capture_output=True, text=True, errors="replace", timeout=90)
        (ROOT / (alias + ".stdout")).write_text(p.stdout, encoding="utf-8")
        (ROOT / (alias + ".stderr")).write_text(p.stderr, encoding="utf-8")
        if p.returncode:
            return dict(alias=alias, exit=p.returncode, state="probe_failed")
        lines = [x for x in p.stdout.splitlines() if x.startswith("{")]
        return dict(alias=alias, exit=0, result=json.loads(lines[-1]))
    except (OSError, subprocess.TimeoutExpired, ValueError, IndexError):
        return dict(alias=alias, state="probe_failed")


def main():
    repo = ROOT / "candidate"
    assert not repo.exists(), "Preparation already exists; inspect saved state before reusing"
    git(["clone", "--no-checkout", "--filter=blob:none", "--single-branch", "--branch",
         "codex/urma-dispatch-data-as-flag-ep16",
         "https://github.com/SilentEmotion/DeepGEMM-Ascend-private.git", str(repo)], "clone", 150)
    git(["-C", str(repo), "checkout", "--detach", REV], "checkout")
    git(["-C", str(repo), "submodule", "update", "--init", "--recursive"], "submodules", 240)
    assert git(["-C", str(repo), "rev-parse", "HEAD"], "revision") == REV
    assert git(["-C", str(repo), "status", "--porcelain"], "status") == ""
    manifest = {str(p.relative_to(repo)): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in (repo / "deep_gemm/include").rglob("*.hpp")}
    (ROOT / "candidate-manifest.json").write_text(json.dumps(dict(revision=REV, headers=manifest), indent=2))
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        hosts = list(pool.map(inspect, range(57, 65)))
    report = dict(revision=REV, candidate_directory=str(repo), preparation_directory=str(ROOT),
                  header_count=len(manifest), hosts=hosts, npu_workload_started=False)
    (ROOT / "preparation.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report))
    assert all(h.get("exit") == 0 for h in hosts), "Some container build probes failed"


if __name__ == "__main__":
    main()
