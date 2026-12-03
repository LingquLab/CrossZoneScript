"""保留固定镜像，仅增加URMA字符设备映射验证SetDevice；退出停止本次临时容器。"""
import datetime
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys

CANDIDATE = "8b395cbbbc3ac57cb6d6cd8ab869338238e3efaa"
ROOT = Path("/home/c00996840/ai/ArcVexa")


def main():
    variant = sys.argv[1] if len(sys.argv) > 1 else "urma-device-probe"
    assert variant in ("urma-device-probe", "urma-ummu-probe", "urma-strace-probe")
    state = ROOT / ".arcvexa/docker-validation" / CANDIDATE
    name = "arc-vexa-docker-" + CANDIDATE[:12] + "-" + variant
    original_name = "arc-vexa-docker-" + CANDIDATE[:12]
    receipt = state / (variant + ".json")
    stage = "validate_scope"
    result = dict(status="failed", candidate=CANDIDATE, phase=variant.replace("-", "_"), operator_tests_run=False,
                  npu_tests_run=False, image_rebuilt=False, source_modified=False, container=name)
    log = None
    claimed = False
    owned_container = False

    def run(argv, timeout=60, capture=False, allowed=(0,)):
        process = subprocess.Popen(list(map(str, argv)), cwd=ROOT, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE if capture else log, stderr=log, start_new_session=True)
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
            raise subprocess.CalledProcessError(process.returncode, "scoped-urma-device-probe-command")
        return process.returncode, out.decode().strip() if capture else ""

    def occupancy():
        inventory = dict(version=1, defaults=dict(devices=[0, 1], probe_timeout_seconds=15),
                         environments=[dict(name="urma-probe-local", ssh="local")])
        checker = ROOT / ".arcvexa/packages/docker" / CANDIDATE[:12] / "unpacked/check_npu_status.py"
        process = subprocess.run([sys.executable, str(checker), "-"], input=json.dumps(inventory).encode(),
                                 stdout=subprocess.PIPE, stderr=log, timeout=60)
        assert process.returncode in (0, 1, 3)
        observed = json.loads(process.stdout)
        compact = [dict(id=item["id"], state=item["state"]) for item in observed["environments"][0]["devices"]]
        return process.returncode == 0 and observed["safe_to_use"], compact

    try:
        assert os.geteuid() == 0 and state.is_dir() and not state.is_symlink()
        assert not receipt.exists(), "probe_already_attempted_requires_inspection"
        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        log_path = ROOT / "run/scripts" / ("green-docker-" + variant + "_" + stamp + ".log")
        log = log_path.open("ab")
        result["logs"] = str(log_path)
        previous = json.loads((state / "smoke.json").read_text())
        assert previous["status"] == "failed" and previous["failed_stage"] == "mc2_ep2_smoke"
        assert previous["api_import_passed"] and previous["owned_container_stopped"]
        if variant in ("urma-ummu-probe", "urma-strace-probe"):
            prerequisite = "urma-ummu-probe" if variant == "urma-strace-probe" else "urma-device-probe"
            prior = json.loads((state / (prerequisite + ".json")).read_text())
            assert prior["status"] == "failed" and prior["failed_stage"] == "set_device_0"
            assert prior["owned_container_stopped"] and prior["devices_passed"] == []
            if variant == "urma-strace-probe":
                assert prior["provider_load_passed"]
        _, text = run(["docker", "container", "inspect", original_name], capture=True)
        original = json.loads(text)[0]
        assert original["State"]["Status"] == "exited" and original["Image"] == previous["image_id"]
        code, _ = run(["docker", "container", "inspect", name], capture=True, allowed=(0, 1))
        assert code == 1, "probe_container_already_exists"
        stage = "occupancy_before"
        idle, observed = occupancy()
        result["pre_test_occupancy"] = observed
        assert idle, "selected_devices_not_idle"
        with receipt.open("x", encoding="utf-8") as output:
            json.dump(dict(result, status="started"), output)
        claimed = True
        stage = "create_container_with_only_urma_device_addition"
        data = ROOT / "run/docker" / (CANDIDATE[:12] + "-" + variant)
        assert not data.is_symlink()
        data.mkdir(exist_ok=True)
        command = ["docker", "run", "--detach", "--name", name, "--workdir", "/opt/arcvexa", "--network", "host", "--ipc", "host"]
        if variant == "urma-strace-probe":
            command += ["--cap-add", "SYS_PTRACE"]
            result["diagnostic_only"] = True
        allowed_mounts = {"/opt/arcvexa/run", "/usr/local/Ascend/driver", "/usr/local/dcmi", "/usr/local/bin/npu-smi",
                          "/opt/arcvexa-host-libs/urma/liburma.so.0", "/opt/arcvexa-host-libs/urma/liburma_common.so.0", "/usr/lib64/urma"}
        for mounted in original["Mounts"]:
            destination = mounted["Destination"]
            assert destination in allowed_mounts
            source = str(data) if destination == "/opt/arcvexa/run" else mounted["Source"]
            assert destination == "/opt/arcvexa/run" or not mounted["RW"]
            suffix = "" if mounted["RW"] else ",readonly"
            command += ["--mount", "type=bind,src=" + source + ",dst=" + destination + suffix]
        if variant in ("urma-ummu-probe", "urma-strace-probe"):
            library = Path("/usr/lib64/libummu.so.1")
            assert library.is_file()
            command += ["--mount", "type=bind,src=" + str(library.resolve()) + ",dst=/opt/arcvexa-host-libs/urma/libummu.so.1,readonly"]
            result["added_library"] = str(library.resolve())
        devices = original["HostConfig"]["Devices"]
        assert {item["PathOnHost"] for item in devices} == {"/dev/davinci0", "/dev/davinci1", "/dev/davinci_manager", "/dev/hisi_hdc"}
        for device in devices:
            assert device["PathOnHost"] == device["PathInContainer"] and device["CgroupPermissions"] == "rwm"
            command += ["--device", device["PathOnHost"] + ":" + device["PathInContainer"]]
        added = sorted(path for path in Path("/dev/uburma").glob("*") if path.is_char_device())
        assert added and len(added) <= 32
        for path in added:
            command += ["--device", str(path) + ":" + str(path)]
        result.update(added_urma_devices=list(map(str, added)), image_id=previous["image_id"])
        command += [previous["image_id"], "sleep", "infinity"]
        owned_container = True
        run(command, timeout=90)
        _, text = run(["docker", "container", "inspect", name], capture=True)
        created = json.loads(text)[0]
        assert created["Image"] == previous["image_id"] and not created["HostConfig"]["Privileged"]
        if variant == "urma-ummu-probe":
            stage = "load_urma_provider"
            loader = "import ctypes; ctypes.CDLL('/usr/lib64/urma/liburma-udma.so'); print('URMA provider loaded')"
            run(["docker", "exec", name, "bash", "/opt/arcvexa/tools/docker/entrypoint.sh", "timeout", "60",
                 "python", "-c", loader], timeout=90)
            result["provider_load_passed"] = True
        if variant == "urma-strace-probe":
            assert created["HostConfig"]["CapAdd"] == ["SYS_PTRACE"]
            stage = "install_strace_in_owned_container"
            apt = ["docker", "exec", name, "apt-get", "-o", "Acquire::http::Proxy=http://141.1.209.5:9999",
                   "-o", "Acquire::https::Proxy=http://141.1.209.5:9999", "-o", "Acquire::https::Verify-Peer=false",
                   "-o", "Acquire::https::Verify-Host=false"]
            run(apt + ["-o", "APT::Update::Error-Mode=any", "update"], timeout=300)
            run(apt + ["install", "-y", "--no-install-recommends", "strace"], timeout=300)
            result["diagnostic_tooling_installed_in_container"] = True
        result["npu_tests_run"] = True
        result["devices_passed"] = []
        for device in ((0,) if variant == "urma-strace-probe" else (0, 1)):
            stage = "set_device_" + str(device)
            probe = "import sys,torch,torch_npu; torch.npu.set_device(int(sys.argv[1])); print('SetDevice passed',sys.argv[1])"
            trace = ["env", "LD_DEBUG=libs,files"] if variant == "urma-ummu-probe" else []
            if variant == "urma-strace-probe":
                trace = ["strace", "-f", "-yy", "-tt", "-s", "160", "-e",
                         "trace=openat,openat2,access,newfstatat,readlink,ioctl", "-o", "/opt/arcvexa/run/strace-device-0.log"]
            code, _ = run(["docker", "exec", name, "bash", "/opt/arcvexa/tools/docker/entrypoint.sh", "timeout",
                 "--signal=TERM", "--kill-after=20s", "180"] + trace + ["python", "-c", probe, str(device)], timeout=210,
                 allowed=(0, 1, 124) if variant == "urma-strace-probe" else (0,))
            if code == 0:
                result["devices_passed"].append(device)
            if variant == "urma-strace-probe":
                stage = "collect_bounded_syscall_evidence"
                path = data / "strace-device-0.log"
                assert path.is_file()
                categories = dict(provider_path_failures=[],device_path_failures=[],ioctl_failures=[],device_open_results=[])
                calls = 0
                inspected = 0
                with path.open(errors="replace") as stream:
                    for line in stream:
                        inspected += len(line)
                        if inspected > 16 * 1024 * 1024:
                            break
                        if re.search(r"\b(openat|newfstatat|ioctl)\(", line): calls += 1
                        compact = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", line.strip())[:500]
                        if "= -1" in line:
                            if "/urma/" in line and len(categories["provider_path_failures"]) < 8:
                                categories["provider_path_failures"].append(compact)
                            if re.search(r"/dev/(?:ub|ummu)|/sys/.*(?:ubcore|uburma|udmac)", line) and len(categories["device_path_failures"]) < 8:
                                categories["device_path_failures"].append(compact)
                            if "ioctl(" in line and len(categories["ioctl_failures"]) < 4:
                                categories["ioctl_failures"].append(compact)
                        if re.search(r'openat.*"/dev/(?:davinci|hisi|ub|ummu)', line) and len(categories["device_open_results"]) < 8:
                            categories["device_open_results"].append(compact)
                assert calls > 0, "syscall_trace_not_collected"
                result.update(diagnostic_complete=True, device_init_exit_code=code, device_init_passed=code == 0,
                              trace_file=str(path), trace_bytes=path.stat().st_size, trace_inspection_limited=inspected > 16 * 1024 * 1024,
                              syscall_evidence=categories)
        result["status"] = "passed"
    except Exception as error:
        result.update(status="failed", failed_stage=stage, error_type=type(error).__name__,
                      exit_code=getattr(error, "returncode", None), partial_work_preserved=True)
    finally:
        if owned_container:
            try:
                run(["docker", "stop", "--time", "20", name], timeout=60)
                result["owned_container_stopped"] = True
            except Exception as error:
                result.update(status="failed", cleanup_error_type=type(error).__name__, owned_container_stopped=False)
        if log:
            try:
                idle, observed = occupancy()
                result["post_test_occupancy"] = observed
                if not idle:
                    result.update(status="failed", occupancy_after_failed=True)
            except Exception as error:
                result.update(status="failed", occupancy_error_type=type(error).__name__)
        if claimed:
            temporary = receipt.with_suffix(".tmp")
            temporary.write_text(json.dumps(result, indent=2), encoding="utf-8")
            os.replace(temporary, receipt)
        if log:
            log.close()
            (ROOT / "run/scripts" / ("green-docker-" + variant + "_final.log")).write_bytes(log_path.read_bytes())
        print(json.dumps(result, ensure_ascii=True))
    return 0 if result["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
