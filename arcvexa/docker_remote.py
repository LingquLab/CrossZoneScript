"""绿区宿主机Docker固定提交分阶段执行器；不输出原始日志或凭据。"""
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tarfile

ROOT = Path("/home/c00996840/ai/ArcVexa")
CANN = Path("/usr/local/Ascend/cann-9.2.0")
PROXY = "http://141.1.209.5:9999"


def digest(path):
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def main():
    phase, candidate, package_name, *build_arguments = sys.argv[1:]
    urma_arguments = build_arguments if phase == "smoke" else []
    if urma_arguments:
        build_arguments = []
    base_arguments = build_arguments[:2] if build_arguments[:1] == ["--base-image"] else []
    miniconda_arguments = build_arguments[len(base_arguments):]
    result = dict(status="failed", phase=phase, candidate=candidate, npu_tests_run=False)
    stage = "validate_scope"
    receipt = None
    log = None
    owned_workload = False
    name = "arc-vexa-docker-" + candidate[:12]
    image = "arcvexa:npu-" + candidate[:12]
    source = ROOT / ".arcvexa/docker-src" / candidate
    package = ROOT / ".arcvexa/packages/docker" / candidate[:12]
    state = ROOT / ".arcvexa/docker-validation" / candidate
    data = ROOT / "run/docker" / candidate[:12]

    def run(command, timeout=120, capture=False, allowed=(0,), cwd=source):
        # 每个命令单独进程组；超时时仅终止本次命令。Docker daemon侧未知状态保留失败receipt供人工检查。
        process = subprocess.Popen(list(map(str, command)), cwd=cwd if cwd.is_dir() else ROOT,
                                   stdin=subprocess.DEVNULL, stdout=subprocess.PIPE if capture else log,
                                   stderr=log, start_new_session=True)
        try:
            out, _ = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.communicate(timeout=15)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.communicate(timeout=15)
            raise
        if process.returncode not in allowed:
            raise subprocess.CalledProcessError(process.returncode, "scoped-docker-" + stage)
        return process.returncode, out.decode("utf-8").strip() if capture else ""

    def write_receipt():
        if receipt is not None:
            temporary = receipt.with_suffix(".tmp")
            temporary.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
            os.replace(temporary, receipt)

    def read_json(path):
        return json.loads(path.read_text(encoding="utf-8"))

    def verify_source():
        assert source.is_dir() and not source.is_symlink(), "isolated_source_missing"
        manifest = read_json(package / "unpacked/manifest.json")
        assert manifest["candidate"] == candidate
        for entry in manifest["repositories"]:
            path = source / entry["path"]
            assert (path / ".git").is_dir() and not (path / ".git").is_symlink()
            _, revision = run(["git", "rev-parse", "HEAD"], cwd=path, capture=True)
            assert revision == entry["commit"], "source_commit_mismatch"
            _, dirty = run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=path, capture=True)
            assert not dirty, "isolated_source_modified"
            _, remotes = run(["git", "remote"], cwd=path, capture=True)
            assert not remotes, "unexpected_source_remote"
        return manifest

    def container_identity():
        code, text = run(["docker", "container", "inspect", name], capture=True, allowed=(0, 1))
        if code:
            return None
        entry = json.loads(text)[0]
        assert entry["Name"] == "/" + name and entry["Config"]["Image"] == image
        assert entry["State"]["Running"], "same_name_container_not_running"
        devices = [item["PathOnHost"] for item in entry["HostConfig"].get("Devices", [])]
        selected = sorted(path for path in devices if re.fullmatch(r"/dev/davinci\d+", path))
        assert selected == ["/dev/davinci0", "/dev/davinci1"], "same_name_device_mismatch"
        assert entry["Image"] == result.get("image_id", entry["Image"]), "same_name_image_mismatch"
        if urma_arguments:
            mounts = {item["Destination"]: item for item in entry["Mounts"]}
            for library in ("liburma.so.0", "liburma_common.so.0"):
                mounted = mounts["/opt/arcvexa-host-libs/urma/" + library]
                assert mounted["Source"] == str((Path(urma_arguments[1]) / library).resolve()) and not mounted["RW"]
            assert "/usr/lib64" not in mounts, "whole_host_library_directory_mounted"
            result["urma_library_mounts_verified"] = True
        return entry

    def occupancy():
        inventory = state / "devices.json"
        inventory.write_text(json.dumps(dict(version=1, defaults=dict(devices=[0, 1], probe_timeout_seconds=15),
            environments=[dict(name="docker-green-local", ssh="local")])), encoding="utf-8")
        code, text = run([sys.executable, package / "unpacked/check_npu_status.py", inventory],
                         capture=True, timeout=60, allowed=(0, 1, 3))
        measured = json.loads(text)
        devices = measured["environments"][0]["devices"]
        compact = [dict(id=item["id"], state=item["state"]) for item in devices]
        assert [item["id"] for item in compact] == [0, 1]
        return code == 0 and measured["safe_to_use"], compact

    try:
        assert re.fullmatch(r"[0-9a-f]{40}", candidate) and int(candidate, 16)
        assert phase in ("preflight", "prepare", "build", "build_resume", "smoke")
        assert not base_arguments or (phase == "build" and base_arguments ==
            ["--base-image", "arcvexa-base:ubuntu24.04-arm64-0441d7a15b4d"])
        assert not miniconda_arguments or (phase == "build" and miniconda_arguments == ["--miniconda-url",
            "https://mirrors.tuna.tsinghua.edu.cn/anaconda/miniconda/Miniconda3-latest-Linux-aarch64.sh"])
        assert not urma_arguments or (phase == "smoke" and urma_arguments == ["--urma-lib-dir", "/usr/lib64"])
        assert os.geteuid() == 0 and ROOT.is_dir() and not ROOT.is_symlink()
        assert Path(package_name) == package
        if phase == "preflight":
            # 只读阶段不创建host目录、receipt或日志；命令输出留在本进程内存。
            def probe(command, timeout=30):
                return subprocess.run(command, cwd=ROOT, stdin=subprocess.DEVNULL,
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
            docker = shutil.which("docker")
            info = probe([docker, "info", "--format", "{{json .ServerVersion}}"], 45) if docker else None
            existing = None
            if docker and info.returncode == 0:
                inspected = probe([docker, "container", "inspect", name])
                if inspected.returncode == 0:
                    item = json.loads(inspected.stdout)[0]
                    existing = dict(name=item["Name"], image=item["Config"]["Image"], state=item["State"]["Status"])
            script = CANN / "set_env.sh"
            activation = probe(["bash", "-c", 'source "$1" >/dev/null', "arcvexa", str(script)]) if script.is_file() else None
            result.update(status="passed", root_identity_verified=True, architecture=os.uname().machine,
                          disk_free_bytes=shutil.disk_usage(ROOT).free, docker_installed=bool(docker),
                          docker_daemon_available=bool(info and info.returncode == 0),
                          cann_root=str(CANN), cann_directory_exists=CANN.is_dir(),
                          cann_activation_passed=bool(activation and activation.returncode == 0),
                          existing_candidate_container=existing, read_only=True)
        else:
            for path in (ROOT / ".arcvexa", ROOT / "run", ROOT / "run/scripts", ROOT / ".arcvexa/docker-src",
                         package.parent, package, state.parent, state):
                assert not path.is_symlink(), "owned_path_is_symlink"
                path.mkdir(parents=True, exist_ok=True)
            receipt = state / (phase + ".json")
            log_path = ROOT / "run/scripts" / ("green-docker-" + phase + "-" + candidate[:12] + ".log")
            log = log_path.open("ab")
            result["logs"] = str(log_path)
            if receipt.is_file():
                previous = read_json(receipt)
                assert previous["candidate"] == candidate and previous["phase"] == phase
                assert previous["status"] == "passed", "previous_phase_incomplete_requires_inspection"
                if phase == "prepare":
                    verify_source()
                    run(["docker", "info"], timeout=45)
                elif phase in ("build", "build_resume"):
                    _, identifier = run(["docker", "image", "inspect", "--format", "{{.Id}}", image], capture=True)
                    assert identifier == previous["image_id"]
                else:
                    result["image_id"] = previous["image_id"]
                    assert container_identity() is not None
                    idle, observed = occupancy()
                    assert idle
                result = dict(previous, reused_completed_phase=True)
            else:
                result["status"] = "started"
                result["started_at_utc"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
                write_receipt()
                if phase == "prepare":
                    stage = "unpack_verified_bundles"
                    unpacked = package / "unpacked"
                    assert not unpacked.is_symlink()
                    unpacked.mkdir(exist_ok=True)
                    with tarfile.open(package / "source.tar") as archive:
                        members = archive.getmembers()
                        assert all(item.isfile() and "/" not in item.name and "\\" not in item.name and item.name not in (".", "..") for item in members)
                        assert len({item.name for item in members}) == len(members)
                        assert all(not (unpacked / item.name).is_symlink() for item in members)
                        archive.extractall(unpacked, members=members)
                    manifest = read_json(unpacked / "manifest.json")
                    assert manifest["candidate"] == candidate
                    for entry in manifest["repositories"]:
                        assert digest(unpacked / entry["bundle"]) == entry["sha256"]
                    stage = "clone_isolated_source"
                    for entry in manifest["repositories"]:
                        destination = source / entry["path"]
                        if (destination / ".git").is_dir():
                            assert (destination / ".git").is_dir(), "existing_isolated_source_incomplete"
                            _, head = run(["git", "rev-parse", "HEAD"], cwd=destination, capture=True)
                            assert head == entry["commit"]
                        else:
                            assert not destination.exists() or (destination.is_dir() and not any(destination.iterdir())), "existing_isolated_source_incomplete"
                            destination.parent.mkdir(parents=True, exist_ok=True)
                            run(["git", "clone", "--no-checkout", unpacked / entry["bundle"], destination], cwd=ROOT, timeout=600)
                            run(["git", "checkout", "--detach", entry["commit"]], cwd=destination)
                            run(["git", "remote", "remove", "origin"], cwd=destination)
                    verify_source()
                    stage = "install_host_docker"
                    run(["bash", source / "tools/docker/host_install.sh", "--install"], timeout=1200)
                    run(["docker", "info"], timeout=45)
                    result.update(status="passed", isolated_source=str(source), source_commit_verified=True,
                                  host_docker_ready=True, existing_deployment_untouched=True)
                elif phase in ("build", "build_resume"):
                    stage = "verify_prepare_receipt"
                    assert read_json(state / "prepare.json")["status"] == "passed"
                    verify_source()
                    assert CANN.is_dir() and (CANN / "set_env.sh").is_file()
                    base_options = []
                    if phase == "build_resume":
                        stage = "verify_registry_failure_and_imported_base"
                        previous = read_json(state / "build.json")
                        assert previous["candidate"] == candidate and previous["phase"] == "build"
                        assert previous["status"] == "failed" and previous["failed_stage"] == "build_npu_image"
                        assert previous["error_type"] == "CalledProcessError" and previous["exit_code"] == 1
                        failed_log = ROOT / "run/scripts" / ("green-docker-build-" + candidate[:12] + ".log")
                        assert "502 Bad Gateway" in failed_log.read_text(encoding="utf-8")
                        base = read_json(state / "base-import.json")
                        assert base["status"] == "passed" and base["candidate"] == candidate
                        assert base["base_image"] == "arcvexa-base:ubuntu24.04-arm64-0441d7a15b4d"
                        assert base["manifest_digest"] == "sha256:0441d7a15b4d567b3e581c598cea45bd2f38cb2834c3b706550c8bebf075064f"
                        _, observed = run(["docker", "image", "inspect", base["base_image"]], capture=True)
                        inspected = json.loads(observed)[0]
                        assert inspected["Id"] == base["image_id"] and inspected["Architecture"] == "arm64"
                        assert inspected["Os"] == "linux"
                        preserved = state / "build.registry.failed.json"
                        if preserved.exists():
                            assert read_json(preserved) == previous
                        else:
                            with preserved.open("x", encoding="utf-8") as output:
                                json.dump(previous, output, indent=2)
                        base_options = ["--base-image", base["base_image"]]
                        result.update(base_image=base["base_image"], base_image_id=base["image_id"],
                            base_manifest_digest=base["manifest_digest"], original_failure_receipt=str(preserved),
                            source_recreated=False, source_commit_verified=True)
                    if base_arguments:
                        stage = "verify_explicit_local_base"
                        base = read_json(state / "base-import.json")
                        assert base["status"] == "passed" and base["candidate"] == candidate
                        assert base["base_image"] == base_arguments[1]
                        assert base["manifest_digest"] == "sha256:0441d7a15b4d567b3e581c598cea45bd2f38cb2834c3b706550c8bebf075064f"
                        _, observed = run(["docker", "image", "inspect", base["base_image"]], capture=True)
                        inspected = json.loads(observed)[0]
                        assert inspected["Id"] == base["image_id"] and inspected["Architecture"] == "arm64"
                        assert inspected["Os"] == "linux"
                        base_options = base_arguments
                        result.update(base_image=base["base_image"], base_image_id=base["image_id"],
                                      base_manifest_digest=base["manifest_digest"], source_commit_verified=True)
                    stage = "build_npu_image"
                    if miniconda_arguments:
                        result["miniconda_installer_url"] = miniconda_arguments[1]
                    run(["bash", source / "tools/docker/build.sh", "--mode", "npu", "--tag", image,
                         "--cann-home", CANN, "--proxy", PROXY, "--insecure"] + base_options + miniconda_arguments, timeout=5100)
                    _, identifier = run(["docker", "image", "inspect", "--format", "{{.Id}}", image], capture=True)
                    verify_source()
                    result.update(status="passed", image=image, image_id=identifier, image_built=True)
                    if phase == "build_resume":
                        completed = dict(result, phase="build", recovered_from="registry_502", recovery_receipt=str(receipt))
                        temporary = state / "build.recovered.tmp"
                        temporary.write_text(json.dumps(completed, indent=2) + "\n", encoding="utf-8")
                        os.replace(temporary, state / "build.json")
                else:
                    stage = "verify_build_receipt"
                    built = read_json(state / "build.json")
                    assert built["status"] == "passed"
                    result.update(image=image, image_id=built["image_id"], devices=[0, 1], cleanup="not_started")
                    if urma_arguments:
                        result["urma_lib_dir"] = urma_arguments[1]
                    stage = "occupancy_before"
                    idle, observed = occupancy()
                    result["pre_test_occupancy"] = observed
                    assert idle, "selected_devices_not_confirmed_idle"
                    stage = "start_candidate_container"
                    existing = container_identity()
                    if existing is None:
                        run(["bash", source / "tools/docker/container.sh", "run", "--name", name, "--image", image,
                             "--devices", "0,1", "--data-dir", data] + urma_arguments, timeout=90)
                        assert container_identity() is not None
                    result["container"] = name
                    container = ["bash", source / "tools/docker/container.sh", "exec", "--name", name, "--"]
                    stage = "container_cpu_cli"
                    revision_probe = "from pathlib import Path; import sys; assert Path('REVISION').read_text().strip() == sys.argv[1]"
                    run(container + ["timeout", "60", "python", "-c", revision_probe, candidate], timeout=90)
                    result["runtime_revision_verified"] = True
                    run(container + ["timeout", "60", "python", "arcvexa", "list"], timeout=90)
                    run(container + ["timeout", "60", "python", "arcvexa", "inputs", "preset", "--suite", "smoke", "--plan"], timeout=90)
                    result["cpu_cli_passed"] = True
                    stage = "install_mc2_api"
                    installer = container + ["timeout", "--signal=TERM", "--kill-after=30s", "3600", "bash",
                        "tools/docker/install_backends.sh", "--install", "--profile", "mc2", "--pip-proxy", PROXY,
                        "--pip-timeout", "120", "--conda-insecure"]
                    for host in ("pypi.org", "files.pythonhosted.org", "download.pytorch.org", "download-r2.pytorch.org"):
                        installer += ["--pip-trusted-host", host]
                    owned_workload = True
                    run(installer, timeout=3660)
                    result["installation_passed"] = True
                    stage = "import_mc2_api"
                    probe = "import torch_npu; assert callable(torch_npu.npu_moe_distribute_dispatch_v2); assert callable(torch_npu.npu_moe_distribute_combine_v2)"
                    run(container + ["timeout", "90", "python", "-c", probe], timeout=120)
                    result["api_import_passed"] = True
                    (data / "scripts").mkdir(parents=True, exist_ok=True)
                    versions_probe = ("import json; from pathlib import Path; import torch,torch_npu,numpy; "
                        "Path('/opt/arcvexa/run/scripts/mc2-container-versions.json').write_text(json.dumps(dict("
                        "torch=torch.__version__,torch_npu=torch_npu.__version__,numpy=numpy.__version__)))")
                    run(container + ["timeout", "90", "python", "-c", versions_probe], timeout=120)
                    result["versions"] = read_json(data / "scripts/mc2-container-versions.json")
                    stage = "mc2_ep2_smoke"
                    case = dict(name="docker-mc2-balanced-ep2", workload="mc2", operation="dispatch-combine", timeout=540,
                        input=dict(source="synthetic", tokens_per_rank=32, hidden_size=4096, num_experts=4, topk=1,
                                   dtype="bfloat16", seed=20261203, weights="uniform", routing=dict(pattern="balanced", distinct_ranks=True)),
                        execution=dict(nproc_per_node=2, first_npu=0, master_port=29751, warmup=1, iterations=3, alignment="none"))
                    case_path = data / "scripts/mc2-smoke.json"
                    case_path.write_text(json.dumps(dict(cases=[case]), indent=2), encoding="utf-8")
                    destination = data / "mc2-smoke"
                    result["cleanup"] = "unconfirmed"
                    result["npu_tests_run"] = True
                    run(container + ["timeout", "--signal=TERM", "--kill-after=30s", "600", "python", "arcvexa", "batch",
                        "/opt/arcvexa/run/scripts/mc2-smoke.json", "--output", "/opt/arcvexa/run/mc2-smoke"], timeout=650)
                    summaries = list(destination.glob("*/summary.json"))
                    assert len(summaries) == 1, "operator_summary_missing"
                    records = read_json(summaries[0])
                    ranks = records[0]["nodes"][0].get("operator_results", [])
                    result["rank_statuses"] = [dict(rank=item["rank"], status=item["status"], cleanup=item["cleanup"]) for item in ranks]
                    assert records[0]["status"] == "passed" and len(ranks) == 2
                    assert all(item["status"] == "passed" and item["cleanup"] == "completed" for item in ranks)
                    result.update(cleanup="completed", npu_smoke_passed=True, summary=str(summaries[0]))
                    stage = "occupancy_after"
                    idle, observed = occupancy()
                    result["post_test_occupancy"] = observed
                    assert idle
                    result["status"] = "passed"
                write_receipt()
    except Exception as exc:
        result.update(status="failed", failed_stage=stage, error_type=type(exc).__name__,
                      exit_code=getattr(exc, "returncode", None), partial_work_preserved=True)
        if isinstance(exc, AssertionError) and re.fullmatch(r"[a-z_]{1,100}", str(exc)):
            result["reason"] = str(exc)
        if phase == "smoke" and owned_workload and log is not None:
            try:
                run(["docker", "stop", "--time", "30", name], timeout=60)
                result["owned_container_stopped"] = True
            except Exception:
                result["owned_container_stopped"] = False
            try:
                _, observed = occupancy()
                result["post_test_occupancy"] = observed
            except Exception:
                result["post_test_occupancy"] = "indeterminate"
        try:
            write_receipt()
        except Exception as receipt_error:
            result["receipt_write_error"] = type(receipt_error).__name__
    finally:
        if log is not None:
            log.close()
    print(json.dumps(result, ensure_ascii=True))
    return 0 if result["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
