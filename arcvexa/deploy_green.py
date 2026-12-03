"""将已核对的 PR #2 源码部署到两台绿区服务器，不安装设备依赖。"""
import fnmatch
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile


COMMIT = "ca2f19228625c9fab77c9e232b1b62caff2ae24b"
PREVIOUS_COMMIT = "027c481f8ecacb6b19d46491d742033e2583f38f"
SIMAI = "00a5e10b7f82c824f2e9937ce33e55830bd43f93"
AICB = "9f35f09c63c17043e5d504c3018a962674fd0f56"
HOSTS = ["141.62.19.18", "141.62.19.63"]
TARGET = "/home/c00996840/ai/ArcVexa"


REMOTE_VERIFY = '''import hashlib,json,os,pathlib,subprocess,sys
payload = json.loads(PAYLOAD)
root = pathlib.Path(payload['target'])
assert sys.version_info >= (3,8)
assert root.is_dir() and not root.is_symlink()
for name, item in payload['files'].items():
    path = root / name
    assert path.is_file() and not path.is_symlink(), 'missing_or_unsafe_file'
    assert path.stat().st_size == item['size'], 'size_mismatch'
    digest = hashlib.sha256()
    with path.open('rb') as source:
        for chunk in iter(lambda: source.read(1048576), b''):
            digest.update(chunk)
    assert digest.hexdigest() == item['sha256'], 'hash_mismatch'
    path.chmod(item['mode'])
assert (root/'REVISION').read_text().strip() == payload['commit']
for name in ('.git','third_party/SimAI/.git','third_party/SimAI/aicb/.git'):
    assert not (root/name).exists(), 'git_metadata_deployed'
logdir = root/'run/scripts'
logdir.mkdir(parents=True,exist_ok=True)
commands = [('--help',),('list',),('inputs','simai','--help')]
with (logdir/'green-deploy-smoke.log').open('wb') as log:
    for args in commands:
        result = subprocess.run([sys.executable,'-B',str(root/'arcvexa'),*args],cwd=root,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=45)
        log.write(result.stdout)
        log.write(result.stderr)
        assert result.returncode == 0, 'entrypoint_check_failed'
        if args == ('list',):
            catalog = json.loads(result.stdout)
            assert isinstance(catalog,(dict,list)) and catalog
provenance = {key:payload[key] for key in ('commit','simai_commit','aicb_commit','manifest_sha256')}
provenance.update(branch='codex/arcvexa-platform',verified_files=len(payload['files']))
(root/'.arcvexa').mkdir(exist_ok=True)
(root/'.arcvexa/deployed.json').write_text(json.dumps(provenance,indent=2)+'\\n',encoding='utf-8')
print(json.dumps(dict(target=str(root),commit=payload['commit'],verified_files=len(payload['files']),manifest_sha256=payload['manifest_sha256'],entrypoint_checks=['--help','list','inputs simai --help'],platform_git_metadata_absent=True,dependencies_installed=False,npu_tests_run=False)))
'''


def main():
    base = Path.cwd()
    stage_name = "read_context"
    completed = []
    active_host = None
    context = json.loads((base / "arcvexa-green-deploy-context.json").read_text(encoding="utf-8"))
    previous_manifest = json.loads((base / "arcvexa-green-deployment-manifest.json").read_text(encoding="utf-8"))
    source = Path(context["source"])
    assert source == Path("D:/cross_zone/ArcVexa")
    assert context["commit"] in (PREVIOUS_COMMIT, COMMIT) and context["hosts"] == HOSTS and context["target"] == TARGET
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never", GIT_LFS_SKIP_SMUDGE="1")
    env["PATH"] = str(Path(context["ssh"]).parent) + os.pathsep + env["PATH"]
    git = ["git", "-c", "filter.lfs.process=", "-c", "filter.lfs.smudge=", "-c", "filter.lfs.required=false"]
    log_path = base / "arcvexa-green-deployment.log"
    try:
        with log_path.open("w", encoding="utf-8") as log:
            def run(command, cwd=base, timeout=60, capture=False, data=None):
                result = subprocess.run(list(map(str, command)), cwd=cwd, env=env, input=data,
                                        stdout=subprocess.PIPE if capture else log, stderr=log, timeout=timeout)
                if result.returncode:
                    raise subprocess.CalledProcessError(result.returncode, "scoped-deploy-command")
                return result.stdout.decode("utf-8").strip() if capture else ""

            def ssh(host, script, timeout=90):
                command = [context["ssh"], "-i", context["private_key_path"], "-o", "IdentitiesOnly=yes",
                           "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", "-o", "StrictHostKeyChecking=accept-new",
                           "root@" + host, "python3 -"]
                return run(command, timeout=timeout, capture=True, data=script.encode("utf-8"))

            stage_name = "update_source_to_current_pr2"
            assert run(git + ["branch", "--show-current"], cwd=source, capture=True) == "codex/arcvexa-platform"
            assert run(git + ["remote", "get-url", "origin"], cwd=source, capture=True) == "https://github.com/LingquLab/ArcVexa.git"
            assert not run(git + ["status", "--porcelain"], cwd=source, capture=True)
            previous = run(git + ["rev-parse", "HEAD"], cwd=source, capture=True)
            assert previous in (PREVIOUS_COMMIT, COMMIT)
            if previous != COMMIT:
                run(git + ["fetch", "--depth", "2", "origin", "codex/arcvexa-platform"], cwd=source, timeout=120)
                assert run(git + ["rev-parse", "FETCH_HEAD"], cwd=source, capture=True) == COMMIT
                run(git + ["merge", "--ff-only", COMMIT], cwd=source)
            context["commit"] = COMMIT
            (base / "arcvexa-green-deploy-context.json").write_text(json.dumps(context, indent=2), encoding="utf-8")
            stage_name = "verify_source"
            for checkout, revision in ((source, COMMIT), (source/"third_party/SimAI", SIMAI),
                                       (source/"third_party/SimAI/aicb", AICB)):
                assert run(git + ["rev-parse", "HEAD"], cwd=checkout, capture=True) == revision
                assert not run(git + ["status", "--porcelain"], cwd=checkout, capture=True)

            stage_name = "prepare_canonical_source"
            cache = source / "run/scripts/cache"
            cache.mkdir(parents=True, exist_ok=True)
            temporary = Path(tempfile.mkdtemp(prefix="green-deploy-", dir=cache))
            stage = temporary / "source"
            stage.mkdir()
            modes = {}
            for index, (checkout, prefix) in enumerate(((source, ""), (source/"third_party/SimAI", "third_party/SimAI"),
                                                       (source/"third_party/SimAI/aicb", "third_party/SimAI/aicb"))):
                archive_path = temporary / (str(index) + ".tar")
                run(git + ["archive", "--format=tar", "--output=" + str(archive_path), "HEAD"], cwd=checkout)
                with tarfile.open(archive_path) as archive:
                    for member in archive:
                        name = PurePosixPath(member.name)
                        assert not name.is_absolute() and ".." not in name.parts
                        assert member.isdir() or member.isfile(), "nonregular_archive_entry"
                        relative = PurePosixPath(prefix) / name
                        path = stage.joinpath(*relative.parts)
                        if member.isdir():
                            path.mkdir(parents=True, exist_ok=True)
                        else:
                            path.parent.mkdir(parents=True, exist_ok=True)
                            with archive.extractfile(member) as incoming, path.open("wb") as outgoing:
                                shutil.copyfileobj(incoming, outgoing)
                            modes[relative.as_posix()] = member.mode & 0o777
            assert (stage / "REVISION").read_text().strip() == COMMIT
            selected = sorted(path.name for path in stage.iterdir())
            cluster = stage / "configs/cluster"
            (cluster / "local.env").write_bytes(("MULTI_NODE_SSH_USER=root\nMULTI_NODE_DEPLOY_TARGET_DIR=" + TARGET +
                                                "\nMULTI_NODE_SSH_PRIVATE_KEY=" + shlex.quote(Path(context["private_key_path"]).as_posix()) + "\n").encode())
            (cluster / "ssh_hosts").write_bytes(("# 0-green-nodes\n" + "".join(host + ":KEY_AUTH_ONLY\n" for host in HOSTS)).encode())
            logdir = stage / "run/scripts"
            logdir.mkdir(parents=True)
            selection = logdir / "green-sync-paths.conf"
            selection.write_bytes(("\n".join(selected) + "\n").encode())
            excludes = [line.strip() for line in (cluster / "sync_excludes.conf").read_text().splitlines()
                        if line.strip() and not line.lstrip().startswith("#")]
            files = {}
            for path in stage.rglob("*"):
                if not path.is_file():
                    continue
                name = path.relative_to(stage).as_posix()
                if name.split("/", 1)[0] not in selected or any(fnmatch.fnmatchcase(name, pattern) or
                    fnmatch.fnmatchcase(name, pattern.rstrip("/") + "/*") for pattern in excludes):
                    continue
                files[name] = dict(sha256=hashlib.sha256(path.read_bytes()).hexdigest(), size=path.stat().st_size,
                                   mode=modes[name])
            manifest_hash = hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()
            payload = dict(target=TARGET, commit=COMMIT, simai_commit=SIMAI, aicb_commit=AICB,
                           files=files, manifest_sha256=manifest_hash)
            (base / "arcvexa-green-deployment-candidate.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")

            stage_name = "verify_owned_existing_targets"
            for active_host in HOSTS:
                probe = "import hashlib,json,pathlib,sys\np=pathlib.Path(" + repr(TARGET) + ")\nassert sys.version_info>=(3,8)\nassert p.is_dir() and not p.is_symlink()\nold=json.loads(" + repr(json.dumps(previous_manifest)) + ")\nnew=json.loads(" + repr(json.dumps(payload)) + ")\nrevision=(p/'REVISION').read_text().strip()\nexpected=old if revision==old['commit'] else new\nassert revision==expected['commit']\nfor name,item in expected['files'].items():\n path=p/name\n assert path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest()==item['sha256'], 'existing_deployment_modified'\nprint('ready')"
                assert ssh(active_host, probe, timeout=45) == "ready"
            active_host = None
            stage_name = "sync_sources"
            run([context["bash"], "--noprofile", "--norc", stage/"tools/cluster/sync_files.sh", "--sync", "--all",
                 "--target-dir", TARGET, "--user", "root", "--jobs", "2", "--config", selection], cwd=stage, timeout=660)

            stage_name = "verify_deployment"
            remote = REMOTE_VERIFY.replace("PAYLOAD", repr(json.dumps(payload)))
            for active_host in HOSTS:
                result = json.loads(ssh(active_host, remote, timeout=180))
                assert result["commit"] == COMMIT and result["verified_files"] == len(files)
                completed.append(dict(host=active_host, **result))
                (base / "arcvexa-green-deployment-results.json").write_text(json.dumps(completed, indent=2), encoding="utf-8")
            (base / "arcvexa-green-deployment-manifest.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
            assert not run(git + ["status", "--porcelain"], cwd=source, capture=True)
        print(json.dumps(dict(status="passed", source=str(source), branch="codex/arcvexa-platform", commit=COMMIT,
                             canonical_git_archive_used=True, source_working_tree_clean=True, deployments=completed)))
    except Exception as exc:
        print(json.dumps(dict(status="failed", stage=stage_name, host=active_host, error_type=type(exc).__name__,
                              exit_code=getattr(exc, "returncode", None), completed_deployments=completed,
                              partial_work_preserved=True, log_saved_locally=True)), file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
