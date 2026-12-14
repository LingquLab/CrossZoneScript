"""Resume from verified source; inspect storage without downloading again."""
import ast
import concurrent.futures
import hashlib
import json
from pathlib import Path
import shlex
import subprocess
from prepare_843 import ENV, GIT, ROOT, REV, SSH


def git(*args):
    p = subprocess.run([GIT, "-c", "core.longpaths=true", *args], capture_output=True,
                       text=True, errors="replace", env=ENV, timeout=30)
    assert p.returncode == 0, "Candidate verification failed"
    return p.stdout.strip()


repo = ROOT / "candidate"
assert git("-C", str(repo), "rev-parse", "HEAD") == REV
assert not git("-C", str(repo), "status", "--porcelain")
for name, expected in (("deep-jit", "18fe520b0473fc45d32d2f0e86923da707de19ab"),
                       ("magic_enum", "b233b96e49d371bad00300f59b5ba581100b8745")):
    assert git("-C", str(repo / "third-party" / name), "rev-parse", "HEAD") == expected
tree = ast.parse(Path(__file__).with_name("fix_source_843.py").read_text())
probe = next(ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
             and any(isinstance(target, ast.Name) and target.id == "PROBE" for target in node.targets))
compile(probe, "storage_probe", "exec")


def inspect(n):
    alias = "ep64-" + str(n)
    p = subprocess.run([SSH, "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", alias,
                        "docker exec deepep_test python3 -c " + shlex.quote(probe)],
                       capture_output=True, text=True, errors="replace", timeout=60)
    (ROOT / (alias + "-storage.stdout")).write_text(p.stdout, encoding="utf-8")
    (ROOT / (alias + "-storage.stderr")).write_text(p.stderr, encoding="utf-8")
    lines = [line for line in p.stdout.splitlines() if line.startswith("{")]
    return dict(alias=alias, exit=p.returncode, result=json.loads(lines[-1]) if lines else None)


headers = {str(p.relative_to(repo)): hashlib.sha256(p.read_bytes()).hexdigest()
           for p in (repo / "deep_gemm/include").rglob("*.hpp")}
(ROOT / "candidate-manifest.json").write_text(json.dumps(dict(revision=REV, headers=headers), indent=2))
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
    hosts = list(pool.map(inspect, range(57, 65)))
report = dict(read_only=True, revision=REV, source_clean=True, header_count=len(headers),
              candidate_directory=str(repo), hosts=hosts, npu_workload_started=False)
(ROOT / "build-readiness.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
print(json.dumps(report))
assert all(row["exit"] == 0 and row["result"] for row in hosts), "Container storage inspection failed"
