"""按固定提交分阶段验证绿区Docker；stdout只返回小型脱敏JSON。"""
import argparse
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess
import tarfile

CANDIDATE = "66a3aeacf28f77582518ca2080ff5757cbf286e3"
HOSTS = ["141.62.19.18", "141.62.19.63"]
TARGET = "/home/c00996840/ai/ArcVexa"
PROXY = "http://141.1.209.5:9999"
REPOSITORIES = (
    "", "third_party/SimAI", "third_party/SimAI/aicb", "third_party/ops-transformer",
    "third_party/ops-transformer/3rdparty/catlass", "third_party/TileXR",
    "third_party/TileXR/3rdparty/spdlog", "third_party/TileXR/3rdparty/picojson",
    "third_party/deepep-lueelu", "third_party/deepep-lueelu/third-party/shmem",
    "third_party/DeepEP-Ascend", "third_party/DeepEP-Ascend/third-party/deep_jit",
)


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as incoming:
        for chunk in iter(lambda: incoming.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError("invalid_driver_arguments")


def main(phase, verify_previous=False, base_image=None, miniconda_url=None, urma_lib_dir=None):
    stage = "arguments"
    base = Path.cwd()
    results = []
    logs_saved = False
    parser = Parser(description=__doc__)
    parser.add_argument('--args-file', type=Path, help='Bridge提供的参数JSON；当前阶段只接受空对象')
    try:
        options = parser.parse_args()
        if options.args_file:
            assert json.loads(options.args_file.read_text(encoding='utf-8')) == {}, 'unsupported_script_arguments'
        assert phase in ("preflight", "prepare", "build", "build_resume", "smoke")
        assert base_image is None or (phase == "build" and base_image == "arcvexa-base:ubuntu24.04-arm64-0441d7a15b4d")
        assert miniconda_url is None or (phase == "build" and miniconda_url ==
            "https://mirrors.tuna.tsinghua.edu.cn/anaconda/miniconda/Miniconda3-latest-Linux-aarch64.sh")
        assert urma_lib_dir is None or (phase == "smoke" and urma_lib_dir == "/usr/lib64")
        assert len(CANDIDATE) == 40 and int(CANDIDATE, 16) != 0, "candidate_not_pinned"
        recovered = None
        if verify_previous:
            stage = 'inspect_saved_preflight'
            previous = base / 'runs/green-arcvexa-docker-preflight/1/execution'
            receipt = json.loads((previous / 'execution.json').read_text(encoding='utf-8'))
            failed = json.loads((previous / 'stdout.log').read_text(encoding='utf-8'))
            assert receipt['status'] == 'EXITED' and receipt['exit_code'] == 1, 'previous_execution_not_terminal'
            assert failed['phase'] == 'preflight' and failed['candidate'] == CANDIDATE
            assert failed['failed_stage'] == 'arguments' and failed['logs_saved_locally'] is False, 'different_saved_failure_requires_inspection'
            recovered = dict(previous_failed_stage='arguments', previous_exit_code=1,
                             remote_checks_not_started=True, bridge_args_file_supported=True)
        stage = "read_green_context"
        context = json.loads((base / "arcvexa-green-deploy-context.json").read_text(encoding="utf-8"))
        source = Path(context["source"])
        assert source == Path("D:/cross_zone/ArcVexa")
        assert context["hosts"] == HOSTS and context["target"] == TARGET
        assert Path(context["private_key_path"]).is_file()
        env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never", GIT_LFS_SKIP_SMUDGE="1")
        env["PATH"] = str(Path(context["ssh"]).parent) + os.pathsep + env.get("PATH", "")
        git = ["git", "-c", "filter.lfs.process=", "-c", "filter.lfs.smudge=", "-c", "filter.lfs.required=false"]
        log_path = base / ("green-docker-" + phase + "-driver.log")
        package = None
        with log_path.open("wb") as driver_log:
            logs_saved = True
            def run(command, cwd=base, timeout=120, capture=False, data=None, log=driver_log):
                p = subprocess.run(list(map(str, command)), cwd=cwd, env=env, input=data,
                                   stdout=subprocess.PIPE if capture else log, stderr=log, timeout=timeout)
                if p.returncode:
                    raise subprocess.CalledProcessError(p.returncode, "scoped-docker-driver-command")
                return p.stdout.decode("utf-8").strip() if capture else ""

            def ssh_command(host, command):
                return [context["ssh"], "-i", context["private_key_path"], "-o", "IdentitiesOnly=yes",
                        "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", "-o", "StrictHostKeyChecking=accept-new",
                        "root@" + host, command]

            if phase == "prepare":
                stage = "update_green_windows_source"
                assert run(git + ["branch", "--show-current"], cwd=source, capture=True) == "codex/arcvexa-platform"
                assert run(git + ["remote", "get-url", "origin"], cwd=source, capture=True) == "https://github.com/LingquLab/ArcVexa.git"
                assert not run(git + ["status", "--porcelain"], cwd=source, capture=True)
                previous = run(git + ["rev-parse", "HEAD"], cwd=source, capture=True)
                if previous != CANDIDATE:
                    run(git + ["fetch", "origin", CANDIDATE], cwd=source, timeout=180)
                    assert run(git + ["rev-parse", "FETCH_HEAD"], cwd=source, capture=True) == CANDIDATE
                    run(git + ["merge", "--ff-only", CANDIDATE], cwd=source)
                assert run(git + ["rev-parse", "HEAD"], cwd=source, capture=True) == CANDIDATE
                stage = "bundle_fixed_sources"
                cache = source / "run/scripts/docker-green-bundles" / CANDIDATE
                cache.mkdir(parents=True, exist_ok=True)
                entries = []
                for index, relative in enumerate(REPOSITORIES):
                    checkout = source / relative
                    revision = run(git + ["rev-parse", "HEAD"], cwd=checkout, capture=True)
                    assert not run(git + ["status", "--porcelain"], cwd=checkout, capture=True)
                    if relative:
                        parent = next(item for item in reversed(entries) if relative.startswith(item["path"] + "/") or not item["path"])
                        local = relative[len(parent["path"]):].lstrip("/")
                        pinned = run(git + ["ls-tree", "HEAD", "--", local], cwd=source / parent["path"], capture=True)
                        assert pinned.startswith("160000 commit " + revision + "\t"), "submodule_pin_mismatch"
                    else:
                        assert revision == CANDIDATE
                    bundle = cache / ("repo-%02d.bundle" % index)
                    if bundle.exists():
                        run(git + ["bundle", "verify", bundle], cwd=checkout)
                        head = run(git + ["bundle", "list-heads", bundle, "HEAD"], cwd=checkout, capture=True)
                        assert head.split()[0] == revision
                    else:
                        run(git + ["bundle", "create", bundle, "HEAD"], cwd=checkout, timeout=600)
                    entries.append(dict(path=relative, commit=revision, bundle=bundle.name, sha256=sha256(bundle)))
                manifest = cache / "manifest.json"
                manifest.write_text(json.dumps(dict(candidate=CANDIDATE, repositories=entries), indent=2), encoding="utf-8")
                package = cache / (CANDIDATE + ".tar")
                with tarfile.open(package, "w") as archive:
                    for name in ["manifest.json"] + [entry["bundle"] for entry in entries]:
                        archive.add(cache / name, arcname=name)
                    archive.add(Path(__file__).with_name("diagnostics") / "check_npu_status.py", arcname="check_npu_status.py")

            stage = "remote_" + phase
            code = Path(__file__).with_name("docker_remote.py").read_bytes()
            package_root = TARGET + "/.arcvexa/packages/docker/" + CANDIDATE[:12]

            def host_phase(host):
                with (base / ("green-docker-" + phase + "-" + host + ".log")).open("wb") as host_log:
                    try:
                        if package is not None:
                            command = "/usr/bin/python3.11 -c " + shlex.quote(
                                "from pathlib import Path; p=Path(" + repr(package_root) + "); p.mkdir(parents=True,exist_ok=True); assert not p.is_symlink()")
                            run(ssh_command(host, command), log=host_log)
                            scp = str(Path(context["ssh"]).with_name("scp.exe"))
                            run([scp, "-i", context["private_key_path"], "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes",
                                 "-o", "ConnectTimeout=15", package, "root@" + host + ":" + package_root + "/source.tar"], timeout=600, log=host_log)
                        arguments = [phase, CANDIDATE, package_root]
                        if base_image is not None:
                            arguments += ["--base-image", base_image]
                        if miniconda_url is not None:
                            arguments += ["--miniconda-url", miniconda_url]
                        if urma_lib_dir is not None:
                            arguments += ["--urma-lib-dir", urma_lib_dir]
                        command = "/usr/bin/python3.11 -B - " + " ".join(map(shlex.quote, arguments))
                        p = subprocess.run(ssh_command(host, command), env=env, input=code, stdout=subprocess.PIPE,
                                           stderr=host_log, timeout={"preflight": 120, "prepare": 1800, "build": 5400, "build_resume": 5400, "smoke": 4900}[phase])
                        host_log.write(p.stdout)
                        payload = json.loads(p.stdout)
                        assert payload["phase"] == phase and payload["candidate"] == CANDIDATE
                        return dict(host=host, ssh_exit_code=p.returncode, **payload)
                    except Exception as exc:
                        return dict(host=host, status="failed", phase=phase, candidate=CANDIDATE,
                                    error_type=type(exc).__name__, exit_code=getattr(exc, "returncode", None), logs_saved_locally=True)

            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(host_phase, HOSTS))
        passed = all(item.get("status") == "passed" and item.get("ssh_exit_code") == 0 for item in results)
        report = dict(status="passed" if passed else "failed", phase=phase, candidate=CANDIDATE,
                      hosts=results, logs_saved_locally=True)
        if recovered:
            report['recovery'] = recovered
        (base / ("green-docker-" + phase + "-results.json")).write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(json.dumps(report, ensure_ascii=True))
        return 0 if passed else 1
    except Exception as exc:
        print(json.dumps(dict(status="failed", phase=phase, candidate=CANDIDATE, failed_stage=stage,
                              error_type=type(exc).__name__, exit_code=getattr(exc, "returncode", None),
                              logs_saved_locally=logs_saved), ensure_ascii=True))
        return 1


if __name__ == "__main__":
    raise SystemExit(main("preflight"))
