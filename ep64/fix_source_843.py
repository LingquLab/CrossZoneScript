"""Complete only required pinned submodules, then inspect storage/toolchain caches."""
import concurrent.futures
import hashlib
import json
from pathlib import Path
import shlex
import subprocess
from prepare_843 import ENV, GIT, ROOT, REV, SSH, git

repo = ROOT / "candidate"
assert git(["-C", str(repo), "rev-parse", "HEAD"], "resume-revision") == REV
git(["-c", "core.longpaths=true", "-C", str(repo), "submodule", "update", "--init", "--recursive",
     "--", "third-party/deep-jit", "third-party/magic_enum"], "required-submodules", 300)
expected = {"third-party/deep-jit": "18fe520b0473fc45d32d2f0e86923da707de19ab",
            "third-party/magic_enum": "b233b96e49d371bad00300f59b5ba581100b8745"}
for name, revision in expected.items():
    assert git(["-C", str(repo / name), "rev-parse", "HEAD"], name.split("/")[-1] + "-revision") == revision
assert not git(["-C", str(repo), "status", "--porcelain"], "resume-status")

PROBE = r'''
import json,os,shutil
from pathlib import Path
storage=[]
for name in ('/workspace','/share','/assets','/runtime','/home','/tmp','/root','/opt'):
 p=Path(name)
 if p.is_dir():
  u=shutil.disk_usage(p)
  storage.append(dict(path=name,free_bytes=u.free,total_bytes=u.total))
candidates=[]
for root in ('/opt','/usr/local','/assets','/runtime','/share'):
 for pattern in ('*/bin/*g++*','*/*/bin/*g++*','*/include/c++/*/format','*/*/include/c++/*/format','*/pkgs/gcc*','*/pkgs/gxx*','*/pkgs/libstdc*'):
  try:
   for p in Path(root).glob(pattern):
    candidates.append(str(p))
    if len(candidates)>=50:break
  except OSError:pass
  if len(candidates)>=50:break
 if len(candidates)>=50:break
print(json.dumps(dict(storage=storage,toolchain_candidates=candidates)))
'''


def inspect(n):
    alias = "ep64-" + str(n)
    p = subprocess.run([SSH, "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", alias,
                        "docker exec deepep_test python3 -c " + shlex.quote(PROBE)],
                       capture_output=True, text=True, errors="replace", timeout=45)
    (ROOT / (alias + "-storage.stderr")).write_text(p.stderr, encoding="utf-8")
    lines = [line for line in p.stdout.splitlines() if line.startswith("{")]
    return dict(alias=alias, exit=p.returncode, result=json.loads(lines[-1]) if lines else None)


headers = {str(p.relative_to(repo)): hashlib.sha256(p.read_bytes()).hexdigest()
           for p in (repo / "deep_gemm/include").rglob("*.hpp")}
(ROOT / "candidate-manifest.json").write_text(json.dumps(dict(revision=REV, headers=headers), indent=2))
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
    hosts = list(pool.map(inspect, range(57, 65)))
report = dict(revision=REV, required_submodules=expected, source_clean=True,
              optional_editor_submodule_initialized=False, header_count=len(headers),
              candidate_directory=str(repo), hosts=hosts, npu_workload_started=False)
(ROOT / "source-ready.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
print(json.dumps(report))
assert all(row["exit"] == 0 and row["result"] for row in hosts), "Storage inspection failed"
