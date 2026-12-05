# Copyright (c) 2026 TileXR Project.
# 校验固定 bundle，建立独立 worktree，再通过 tssh 做无远端写入、无 NPU 启动的环境检查。
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

REVISION = "81bb1db4795e855d0251830627bf09aea43f299b"
BUNDLE_HASH = "f3a64ab5f30ee773b71741743dc389954e91c3e7c01e35e61c1aa005b441781f"
BASE = "3ce0285df164abbb52beff5a320ce52452964310"


def main():
    repository = Path("D:/workspace/TileXR")
    worktree = repository / ".worktrees" / "pr271-green-assessment-81bb1db4"
    bundle = Path(__file__).parent / "resources" / "tilexr-81bb1db4.bundle"
    assert hashlib.sha256(bundle.read_bytes()).hexdigest() == BUNDLE_HASH, "bundle hash mismatch"

    def git(*args):
        return subprocess.run(["git", "-C", str(repository), *args], capture_output=True,
                              text=True, timeout=60)

    assert git("cat-file", "-e", BASE + "^{commit}").returncode == 0, "bundle prerequisite unavailable"
    assert git("bundle", "verify", str(bundle)).returncode == 0, "bundle verify failed"
    assert git("fetch", str(bundle), "refs/heads/codex/alltoall-mem-16p-32kib").returncode == 0, "bundle import failed"
    if not worktree.exists():
        assert git("worktree", "add", "--detach", str(worktree), REVISION).returncode == 0, "worktree creation failed"
    head = subprocess.run(["git", "-C", str(worktree), "rev-parse", "HEAD"],
                          capture_output=True, text=True, timeout=20)
    assert head.returncode == 0 and head.stdout.strip() == REVISION, "worktree revision mismatch"

    inventory_path = worktree / "tools" / "tssh" / "clusters.json"
    inventory = json.loads(inventory_path.read_text(encoding="utf-8"))
    hosts = [{"name": "green18", "address": "141.62.19.18"},
             {"name": "green63", "address": "141.62.19.63"}]
    inventory["clusters"]["green-daf-assessment"] = {"user": "root", "hosts": hosts}
    inventory_path.write_text(json.dumps(inventory, indent=2) + "\n", encoding="utf-8")
    remote_script = (Path(__file__).parent / "readonly_environment.sh").read_bytes()
    tssh = worktree / "tools" / "tssh" / "tssh.cmd"
    command = [os.environ.get("COMSPEC", "cmd.exe"), "/d", "/c", str(tssh),
               "-C", "green-daf-assessment", "--connect-timeout", "8", "--timeout", "75",
               "-I", "--", "bash", "-s"]
    result = subprocess.run(command, input=remote_script, capture_output=True, timeout=85)
    print(json.dumps({"revision": REVISION, "bundle_sha256": BUNDLE_HASH,
                      "worktree": str(worktree), "code_prepared": True,
                      "local_modification": "task-local tssh inventory only; no tracked production code edited",
                      "remote_scope": "read only; no key installation, package installation, build or NPU launch",
                      "assessment_exit_code": result.returncode,
                      "assessment_output": result.stdout.decode("utf-8", errors="replace")[:24000],
                      "assessment_error": result.stderr.decode("utf-8", errors="replace")[:2000]}, ensure_ascii=True))
    return 0 if result.returncode == 0 else 3


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (AssertionError, OSError, subprocess.SubprocessError) as error:
        print(json.dumps({"status": "BLOCKED", "error_type": type(error).__name__,
                          "detail": str(error)[:400], "npu_tests_launched": False}))
        sys.exit(3)
