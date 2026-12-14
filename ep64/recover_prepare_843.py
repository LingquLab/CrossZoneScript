"""Inspect the failed preparation without repeating any Git download."""
import concurrent.futures
import json
from pathlib import Path
import re
import subprocess
from prepare_843 import GIT, ENV, inspect

root = Path.cwd() / "ep64-843-preparation"
error_file = root / "submodules.stderr"
assert error_file.is_file(), "Saved submodule log absent from session working directory"
repo = root / "candidate"
text = error_file.read_text(encoding="utf-8", errors="replace")
# Limit the returned evidence to Git failures and associated submodule paths.
lines = [line for line in text.splitlines()
         if any(word in line.lower() for word in ("fatal:", "error:", "failed", "unable", "invalid", "timed out"))]
excerpt = []
for line in lines[-12:]:
    line = re.sub(r"https?://[^\s]+", "<remote-url>", line)
    excerpt.append(line[:400])
revision = subprocess.run([GIT, "-C", str(repo), "rev-parse", "HEAD"],
                          capture_output=True, text=True, timeout=15, env=ENV)
status = subprocess.run([GIT, "-C", str(repo), "submodule", "status", "--recursive"],
                        capture_output=True, text=True, timeout=30, env=ENV)
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
    hosts = list(pool.map(inspect, range(57, 65)))
report = dict(read_only=True, saved_preparation_directory=str(root),
              revision=revision.stdout.strip() if revision.returncode == 0 else None,
              submodule_status=status.stdout.splitlines()[:12], git_error_excerpt=excerpt,
              hosts=hosts, npu_workload_started=False)
Path("recovery-evidence.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
print(json.dumps(report))
assert revision.returncode == 0 and status.returncode == 0, "Saved candidate inspection failed"
