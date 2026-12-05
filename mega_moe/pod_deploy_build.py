#!/usr/bin/env python3
"""从 origin 获取固定候选和子模块，经 SFTP 交付隔离目录并构建 Profiling OFF 版。"""
import hashlib
import json
import logging
from pathlib import Path
import shlex
import subprocess
from pod_common import connect

REVISION = "056e15a3068d82c6420aed2a9b98d2000ce22c88"
TREE = "f1e5685e9de66bf30d6effdcea1cfa60fa549c48"
BRANCH = "codex/mega-moe-urma-single-wqe-probe"
REMOTE = "/tmp/mega-moe-ceab9981-pod47-one-" + REVISION[:8]
ROOT = Path.cwd() / "urma-bench" / REVISION / "pod4-7"


def main(connected_client=None, *, revision=REVISION, tree=TREE, branch=BRANCH, remote=REMOTE, root=ROOT,
         build_kind=None, dependency_source=None):
    logging.disable(logging.CRITICAL)
    root.mkdir(parents=True, exist_ok=True)
    repo = root / "source-git"
    stage = "git_clone"

    def git(args, cwd=None, timeout=180):
        p = subprocess.run(["git", "-c", "core.longpaths=true", *args], cwd=cwd,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
        with (root / "delivery-git.log").open("ab") as log:
            log.write(p.stdout + p.stderr)
        if p.returncode:
            raise RuntimeError("GIT_FAILED")
        return p.stdout.decode("utf-8", "replace").strip()

    client = None
    try:
        if not repo.exists():
            git(["clone", "--no-checkout", "--depth", "1", "--branch", branch,
                 "https://github.com/LingquLab/TileXR.git", str(repo)])
        if git(["remote", "get-url", "origin"], repo) != "https://github.com/LingquLab/TileXR.git":
            raise RuntimeError("ORIGIN_MISMATCH")
        stage = "git_exact_revision"
        git(["fetch", "--depth", "1", "origin", revision], repo)
        git(["checkout", "--detach", revision], repo)
        if git(["rev-parse", "HEAD"], repo) != revision or git(["rev-parse", "HEAD^{tree}"], repo) != tree:
            raise RuntimeError("REVISION_TREE_MISMATCH")
        dependencies = ("3rdparty/spdlog", "3rdparty/picojson")
        if dependency_source is None:
            stage = "submodule_fetch"
            git(["submodule", "update", "--init", "--depth", "1", *dependencies], repo, 240)
            dependency_source = repo
        stage = "submodule_archive"
        pins = {}
        for dependency in dependencies:
            entry, path = git(["ls-tree", revision, "--", dependency], repo).split("\t")
            mode, kind, commit = entry.split()
            if (mode, kind, path) != ("160000", "commit", dependency):
                raise RuntimeError("SUBMODULE_GITLINK_MISMATCH")
            pins[dependency] = commit
        manifest = {"revision": revision, "tree": tree, "archives": []}
        sources = [("source", repo, revision, "source")]
        sources.extend((Path(path).name, dependency_source / path, commit, f"source/{path}")
                       for path, commit in pins.items())
        for label, path, commit, destination in sources:
            if git(["rev-parse", "HEAD"], path) != commit:
                raise RuntimeError("SUBMODULE_REVISION_MISMATCH")
            archive = root / (label + ".tar")
            git(["archive", "--format=tar", "--output=" + str(archive), commit], path)
            manifest["archives"].append({"file": archive.name, "destination": destination,
                "revision": commit, "sha256": hashlib.sha256(archive.read_bytes()).hexdigest()})
        (root / "source-manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        stage = "host0_password_auth"
        client = connected_client if connected_client is not None else connect(0)
        sftp = client.open_sftp()
        stage = "host0_delivery"
        try:
            sftp.stat(remote)
        except FileNotFoundError:
            sftp.mkdir(remote, mode=0o700)
        for name in [x["file"] for x in manifest["archives"]] + ["source-manifest.json"]:
            sftp.put(str(root / name), remote + "/" + name)
        sftp.put(str(Path(__file__).with_name("remote_build.py")), remote + "/remote_build.py")
        sftp.close()
        stage = "host0_build"
        command = ["timeout", "1200", "python3", remote + "/remote_build.py", remote]
        if build_kind is not None:
            command.append(build_kind)
        _, stdout, stderr = client.exec_command(shlex.join(command), timeout=1230)
        output, errors = stdout.read(65537), stderr.read(8193)
        code = stdout.channel.recv_exit_status()
        (root / "host0-build.stdout.json").write_bytes(output)
        (root / "host0-build.stderr.log").write_bytes(errors)
        print(json.dumps({"stage": stage, "revision": revision, "remote_root": remote,
                          "exit": code, "stderr_bytes": len(errors)}))
        if len(output) <= 65536:
            for line in output.decode("utf-8", "replace").splitlines():
                print(json.dumps(json.loads(line), ensure_ascii=False))
        report = json.loads(output)
        return 0 if code == 0 and report["status"] == "PASS" and report["revision"] == revision else 3
    except Exception as exc:
        summary = {"stage": stage, "revision": revision, "error_type": type(exc).__name__}
        (root / "delivery-failure.json").write_text(json.dumps(summary), encoding="utf-8")
        print(json.dumps(summary))
        return 2
    finally:
        if client and connected_client is None:
            client.close()


if __name__ == "__main__":
    raise SystemExit(main())
