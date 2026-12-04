"""仅部署固定host工具覆盖层；原镜像、源码及失败记录保留，退出总是停止本次容器。"""
import base64
import datetime
import hashlib
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys

RUNTIME = "8b395cbbbc3ac57cb6d6cd8ab869338238e3efaa"
TOOLING = sys.argv[1] if len(sys.argv) > 1 else "a967cb95fe4e3cf727a4aa33e8447509b714f596"
VARIANT = sys.argv[2] if len(sys.argv) > 2 else "urma-launcher-probe"
ROOT = Path("/home/c00996840/ai/ArcVexa")


def main():
    assert (VARIANT, TOOLING) in (("urma-launcher-probe", "a967cb95fe4e3cf727a4aa33e8447509b714f596"),
        ("urma-tid-probe", "2dd9a21a9fb441482ad7f4725d61bf9642d6c9b2"))
    state = ROOT / ".arcvexa/docker-validation" / RUNTIME
    receipt = state / (VARIANT + ".json")
    name = "arc-vexa-docker-" + RUNTIME[:12] + "-launcher-" + TOOLING[:7]
    overlay = ROOT / ".arcvexa/docker-tooling" / TOOLING
    data = ROOT / "run/docker" / (RUNTIME[:12] + "-launcher-" + TOOLING[:7])
    result = dict(status="failed", runtime_candidate=RUNTIME, host_tooling_commit=TOOLING,
                  image_rebuilt=False, runtime_source_modified=False, npu_tests_run=False, container=name)
    stage = "validate_scope"
    claimed = False
    owned = False
    log = None

    def run(argv, timeout=60, capture=False, allowed=(0,)):
        p = subprocess.Popen(list(map(str, argv)), cwd=ROOT, stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE if capture else log, stderr=log, start_new_session=True)
        try:
            out, _ = p.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGTERM)
            try:
                p.communicate(timeout=15)
            except subprocess.TimeoutExpired:
                os.killpg(p.pid, signal.SIGKILL)
                p.communicate(timeout=15)
            raise
        if p.returncode not in allowed:
            raise subprocess.CalledProcessError(p.returncode, "scoped-launcher-probe-command")
        return p.returncode, out.decode().strip() if capture else ""

    def occupancy():
        inventory = dict(version=1, defaults=dict(devices=[0, 1], probe_timeout_seconds=15),
                         environments=[dict(name="launcher-probe-local", ssh="local")])
        checker = ROOT / ".arcvexa/packages/docker" / RUNTIME[:12] / "unpacked/check_npu_status.py"
        p = subprocess.run([sys.executable, str(checker), "-"], input=json.dumps(inventory).encode(),
                           stdout=subprocess.PIPE, stderr=log, timeout=60)
        assert p.returncode in (0, 1, 3)
        report = json.loads(p.stdout)
        devices = [dict(id=item["id"], state=item["state"]) for item in report["environments"][0]["devices"]]
        return p.returncode == 0 and report["safe_to_use"], devices

    try:
        assert os.geteuid() == 0 and state.is_dir() and not state.is_symlink()
        assert not receipt.exists(), "probe_already_attempted_requires_inspection"
        assert not overlay.exists() and not overlay.parent.is_symlink() and not data.exists()
        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        log_path = ROOT / "run/scripts" / ("green-docker-" + VARIANT + "_" + stamp + ".log")
        log = log_path.open("xb")
        result["logs"] = str(log_path)
        previous = json.loads((state / "smoke.json").read_text())
        assert previous["status"] == "failed" and previous["api_import_passed"] and previous["owned_container_stopped"]
        prior = json.loads((state / "urma-ummu-probe.json").read_text())
        assert prior["status"] == "failed" and prior["provider_load_passed"] and prior["owned_container_stopped"]
        previous_launcher = None
        if VARIANT == "urma-tid-probe":
            prior = json.loads((state / "urma-launcher-probe.json").read_text())
            assert prior["status"] == "failed" and prior["failed_stage"] == "set_device_0" and prior["owned_container_stopped"]
            assert prior["mount_validation_passed"] and prior["runtime_revision_and_api_verified"]
            _, text = run(["docker", "container", "inspect", prior["container"]], capture=True)
            previous_launcher = json.loads(text)[0]
            assert previous_launcher["State"]["Status"] == "exited" and previous_launcher["Image"] == previous["image_id"]
            assert Path("/dev/ummu/tid").is_char_device()
        for suffix in ("", "-urma-device-probe", "-urma-ummu-probe", "-urma-strace-probe"):
            _, text = run(["docker", "container", "inspect", "arc-vexa-docker-" + RUNTIME[:12] + suffix], capture=True)
            assert json.loads(text)[0]["State"]["Status"] == "exited"
        code, _ = run(["docker", "container", "inspect", name], capture=True, allowed=(0, 1))
        assert code == 1
        stage = "occupancy_before"
        idle, observed = occupancy()
        result["pre_test_occupancy"] = observed
        assert idle, "selected_devices_not_idle"
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 29751))
        with receipt.open("x", encoding="utf-8") as output:
            json.dump(dict(result, status="started"), output)
        claimed = True
        stage = "deploy_fixed_host_tooling"
        assert {item["path"] for item in TOOLING_FILES} == {"tools/docker/container.sh", "tools/common/tool_logging.sh"}
        for item in TOOLING_FILES:
            content = base64.b64decode(item["data"], validate=True)
            assert hashlib.sha256(content).hexdigest() == item["sha256"]
            target = overlay / item["path"]
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        launcher = overlay / "tools/docker/container.sh"
        run(["bash", "-n", launcher])
        result["host_tooling_sha256"] = {item["path"]: item["sha256"] for item in TOOLING_FILES}
        stage = "launch_with_explicit_urma"
        owned = True
        run(["bash", launcher, "run", "--image", previous["image_id"], "--name", name, "--devices", "0,1",
             "--data-dir", data, "--urma-lib-dir", "/usr/lib64", "--urma-devices"], timeout=90)
        _, text = run(["docker", "container", "inspect", name], capture=True)
        container = json.loads(text)[0]
        assert container["Image"] == previous["image_id"] and container["State"]["Running"]
        config = container["HostConfig"]
        assert not config["Privileged"] and not config.get("CapAdd") and config.get("PidMode", "") == ""
        devices = config["Devices"]
        expected = {"/dev/davinci0", "/dev/davinci1", "/dev/davinci_manager", "/dev/hisi_hdc"}
        if VARIANT == "urma-tid-probe":
            expected.add("/dev/ummu/tid")
        urma = {str(path) for path in Path("/dev/uburma").glob("*") if path.is_char_device()}
        assert urma and len(urma) <= 32
        assert {item["PathOnHost"] for item in devices} == expected | urma
        if previous_launcher:
            original_devices = {item["PathOnHost"] for item in previous_launcher["HostConfig"]["Devices"]}
            assert original_devices | {"/dev/ummu/tid"} == expected | urma
            assert "/dev/ummu/tid" not in original_devices
            result["device_mapping_delta"] = ["/dev/ummu/tid"]
        assert all(item["PathOnHost"] == item["PathInContainer"] and item["CgroupPermissions"] == "rwm" for item in devices)
        mounts = {item["Destination"]: item for item in container["Mounts"]}
        for destination in ("liburma.so.0", "liburma_common.so.0", "libummu.so.1", "urma"):
            assert not mounts["/opt/arcvexa-host-libs/urma/" + destination]["RW"]
        assert mounts["/opt/arcvexa-host-libs/urma/urma"]["Source"] == "/usr/lib64/urma"
        if previous_launcher:
            def readonly_mounts(items):
                return {(item["Destination"], item["Source"], item["RW"]) for item in items if item["Destination"] != "/opt/arcvexa/run"}
            assert readonly_mounts(previous_launcher["Mounts"]) == readonly_mounts(container["Mounts"])
        result.update(image_id=container["Image"], added_urma_devices=sorted(urma), mount_validation_passed=True)
        execute = ["bash", launcher, "exec", "--name", name, "--", "timeout", "--signal=TERM", "--kill-after=20s"]
        stage = "verify_runtime_and_api"
        probe = ("from pathlib import Path; import torch,torch_npu; "
                 "assert Path('REVISION').read_text().strip()==" + repr(RUNTIME) + "; "
                 "assert callable(torch_npu.npu_moe_distribute_dispatch_v2); "
                 "assert callable(torch_npu.npu_moe_distribute_combine_v2)")
        run(execute + ["90", "python", "-c", probe], timeout=120)
        result["runtime_revision_and_api_verified"] = True
        result["npu_tests_run"] = True
        result["devices_passed"] = []
        for device in (0, 1):
            stage = "set_device_" + str(device)
            probe = "import torch,torch_npu; torch.npu.set_device(" + str(device) + "); torch.npu.synchronize(); print('SetDevice passed')"
            run(execute + ["180", "python", "-c", probe], timeout=210)
            result["devices_passed"].append(device)
        stage = "mc2_ep2_smoke"
        case = dict(name="docker-mc2-balanced-ep2", workload="mc2", operation="dispatch-combine", timeout=540,
                    input=dict(source="synthetic", tokens_per_rank=32, hidden_size=4096, num_experts=4, topk=1,
                               dtype="bfloat16", seed=20261203, weights="uniform", routing=dict(pattern="balanced", distinct_ranks=True)),
                    execution=dict(nproc_per_node=2, first_npu=0, master_port=29751, warmup=1, iterations=3, alignment="none"))
        (data / "scripts").mkdir(exist_ok=True)
        (data / "scripts/mc2-smoke.json").write_text(json.dumps(dict(cases=[case]), indent=2), encoding="utf-8")
        result["operator_tests_run"] = True
        run(execute + ["600", "python", "arcvexa", "batch", "/opt/arcvexa/run/scripts/mc2-smoke.json",
                       "--output", "/opt/arcvexa/run/mc2-smoke"], timeout=650)
        summaries = list((data / "mc2-smoke").glob("*/summary.json"))
        assert len(summaries) == 1
        records = json.loads(summaries[0].read_text())
        ranks = records[0]["nodes"][0].get("operator_results", [])
        result["rank_statuses"] = [dict(rank=item["rank"], status=item["status"], cleanup=item["cleanup"]) for item in ranks]
        assert records[0]["status"] == "passed" and len(ranks) == 2
        assert all(item["status"] == "passed" and item["cleanup"] == "completed" for item in ranks)
        result.update(status="passed", npu_smoke_passed=True, summary=str(summaries[0]))
    except Exception as error:
        result.update(status="failed", failed_stage=stage, error_type=type(error).__name__,
                      exit_code=getattr(error, "returncode", None), partial_work_preserved=True)
    finally:
        if owned:
            try:
                run(["docker", "stop", "--time", "30", name], timeout=60)
                result["owned_container_stopped"] = True
            except Exception as error:
                result.update(status="failed", owned_container_stopped=False, cleanup_error_type=type(error).__name__)
        if log:
            try:
                idle, observed = occupancy()
                result["post_test_occupancy"] = observed
                if not idle:
                    result.update(status="failed", occupancy_after_failed=True)
            except Exception as error:
                result.update(status="failed", occupancy_error_type=type(error).__name__)
        if claimed:
            temp = receipt.with_suffix(".tmp")
            temp.write_text(json.dumps(result, indent=2), encoding="utf-8")
            os.replace(temp, receipt)
        if log:
            log.close()
            (ROOT / "run/scripts" / ("green-docker-" + VARIANT + "_final.log")).write_bytes(log_path.read_bytes())
        print(json.dumps(result, ensure_ascii=True))
    return 0 if result["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
