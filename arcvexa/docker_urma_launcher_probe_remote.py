"""仅部署固定host工具覆盖层；原镜像、源码及失败记录保留，退出总是停止本次容器。"""
import base64
import datetime
import hashlib
import ipaddress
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
        ("urma-tid-probe", "2dd9a21a9fb441482ad7f4725d61bf9642d6c9b2"),
        ("rdma-hrn5-probe", "379942e479be956b79e2e309ab0db573f60315bf"),
        ("rdma-mapped18-probe", "379942e479be956b79e2e309ab0db573f60315bf"),
        ("rdma-enumerate63-probe", "379942e479be956b79e2e309ab0db573f60315bf"))
    mapped = VARIANT == "rdma-mapped18-probe"
    enumerate63 = VARIANT == "rdma-enumerate63-probe"
    rdma = VARIANT in ("rdma-hrn5-probe", "rdma-mapped18-probe", "rdma-enumerate63-probe")
    rdma_ids = (7, 5) if mapped else (tuple(range(8)) if enumerate63 else (0, 1))
    label = "mapped18" if mapped else ("enumerate63" if enumerate63 else "launcher")
    state = ROOT / ".arcvexa/docker-validation" / RUNTIME
    receipt = state / (VARIANT + ".json")
    name = "arc-vexa-docker-" + RUNTIME[:12] + "-" + label + "-" + TOOLING[:7]
    overlay = ROOT / ".arcvexa/docker-tooling" / (TOOLING + ("-" + label if mapped or enumerate63 else ""))
    data = ROOT / "run/docker" / (RUNTIME[:12] + "-" + label + "-" + TOOLING[:7])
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
        if VARIANT != "urma-launcher-probe":
            prerequisite = "rdma-hrn5-probe" if mapped or enumerate63 else ("urma-tid-probe" if rdma else "urma-launcher-probe")
            prior = json.loads((state / (prerequisite + ".json")).read_text())
            expected_stage = "mc2_ep2_smoke" if rdma else "set_device_0"
            assert prior["status"] == "failed" and prior["failed_stage"] == expected_stage and prior["owned_container_stopped"]
            assert prior["mount_validation_passed"] and prior["runtime_revision_and_api_verified"]
            _, text = run(["docker", "container", "inspect", prior["container"]], capture=True)
            previous_launcher = json.loads(text)[0]
            assert previous_launcher["State"]["Status"] == "exited" and previous_launcher["Image"] == previous["image_id"]
            assert Path("/dev/ummu/tid").is_char_device()
            if rdma:
                assert prior["devices_passed"] == [0, 1]
                for device in rdma_ids:
                    assert Path("/sys/class/infiniband_verbs/uverbs" + str(device) + "/ibdev").read_text().strip() == "hrn5_" + str(device)
            if mapped or enumerate63:
                memory = json.loads((state / "tilexr-memory-probe.json").read_text())
                assert memory["memory_correctness_passed"] and memory["owned_container_stopped"]
            if mapped:
                for device, address in ((7, "10.2.0.11"), (5, "10.2.0.17")):
                    gid = Path("/sys/class/infiniband/hrn5_" + str(device) + "/ports/1/gids/1").read_text().strip()
                    assert str(ipaddress.IPv6Address(gid).ipv4_mapped) == address
                result["npu_rdma_mapping"] = {"0": "uverbs7", "1": "uverbs5"}
            if enumerate63:
                gid = Path("/sys/class/infiniband/hrn5_2/ports/1/gids/1").read_text().strip()
                assert str(ipaddress.IPv6Address(gid).ipv4_mapped) == "10.2.0.22"
                result["rdma_selection"] = "explicit_host_endpoints_0_through_7_for_hccl_enumeration"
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
        command = ["bash", launcher, "run", "--image", previous["image_id"], "--name", name, "--devices", "0,1",
                   "--data-dir", data, "--urma-lib-dir", "/usr/lib64", "--urma-devices"]
        if rdma:
            command += ["--rdma-devices", ",".join(map(str, rdma_ids)), "--rdma-provider", "/usr/lib64/libhrn5-rdmav34.so"]
        run(command, timeout=90)
        _, text = run(["docker", "container", "inspect", name], capture=True)
        container = json.loads(text)[0]
        assert container["Image"] == previous["image_id"] and container["State"]["Running"]
        config = container["HostConfig"]
        assert not config["Privileged"] and not config.get("CapAdd") and config.get("PidMode", "") == ""
        devices = config["Devices"]
        expected = {"/dev/davinci0", "/dev/davinci1", "/dev/davinci_manager", "/dev/hisi_hdc"}
        if VARIANT != "urma-launcher-probe":
            expected.add("/dev/ummu/tid")
        if rdma:
            expected.update("/dev/infiniband/uverbs" + str(device) for device in rdma_ids)
            expected.add("/dev/infiniband/rdma_cm")
        urma = {str(path) for path in Path("/dev/uburma").glob("*") if path.is_char_device()}
        assert urma and len(urma) <= 32
        assert {item["PathOnHost"] for item in devices} == expected | urma
        if previous_launcher:
            original_devices = {item["PathOnHost"] for item in previous_launcher["HostConfig"]["Devices"]}
            delta = {"/dev/ummu/tid"} if VARIANT == "urma-tid-probe" else {
                "/dev/infiniband/uverbs0", "/dev/infiniband/uverbs1", "/dev/infiniband/rdma_cm"}
            if mapped:
                removed = {"/dev/infiniband/uverbs0", "/dev/infiniband/uverbs1"}
                delta = {"/dev/infiniband/uverbs7", "/dev/infiniband/uverbs5"}
                assert original_devices - removed | delta == expected | urma
                result["device_mapping_removed"] = sorted(removed)
            elif enumerate63:
                delta = {"/dev/infiniband/uverbs" + str(device) for device in range(2, 8)}
                assert original_devices | delta == expected | urma
            else:
                assert original_devices | delta == expected | urma and not original_devices & delta
            result["device_mapping_delta"] = sorted(delta)
        assert all(item["PathOnHost"] == item["PathInContainer"] and item["CgroupPermissions"] == "rwm" for item in devices)
        mounts = {item["Destination"]: item for item in container["Mounts"]}
        for destination in ("liburma.so.0", "liburma_common.so.0", "libummu.so.1", "urma"):
            assert not mounts["/opt/arcvexa-host-libs/urma/" + destination]["RW"]
        assert mounts["/opt/arcvexa-host-libs/urma/urma"]["Source"] == "/usr/lib64/urma"
        if previous_launcher:
            def readonly_mounts(items):
                return {(item["Destination"], item["Source"], item["RW"]) for item in items if item["Destination"] != "/opt/arcvexa/run"}
            extra = set()
            if rdma and not mapped and not enumerate63:
                extra = {("/usr/lib/aarch64-linux-gnu/libibverbs/libhrn5-rdmav34.so", str(Path("/usr/lib64/libhrn5-rdmav34.so").resolve()), False),
                         ("/etc/libibverbs.d/hrn5.driver", str(Path("/etc/libibverbs.d/hrn5.driver").resolve()), False)}
            assert readonly_mounts(previous_launcher["Mounts"]) | extra == readonly_mounts(container["Mounts"])
        result.update(image_id=container["Image"], added_urma_devices=sorted(urma), mount_validation_passed=True)
        execute = ["bash", launcher, "exec", "--name", name, "--", "timeout", "--signal=TERM", "--kill-after=20s"]
        stage = "verify_runtime_and_api"
        probe = ("from pathlib import Path; import torch,torch_npu; "
                 "assert Path('REVISION').read_text().strip()==" + repr(RUNTIME) + "; "
                 "assert callable(torch_npu.npu_moe_distribute_dispatch_v2); "
                 "assert callable(torch_npu.npu_moe_distribute_combine_v2)")
        run(execute + ["90", "python", "-c", probe], timeout=120)
        result["runtime_revision_and_api_verified"] = True
        if rdma:
            stage = "load_provider_and_open_selected_rdma_devices"
            (data / "scripts").mkdir(exist_ok=True)
            probe = r'''
import ctypes as ct,json,sys
from pathlib import Path
provider=ct.CDLL('/usr/lib/aarch64-linux-gnu/libibverbs/libhrn5-rdmav34.so')
verbs=ct.CDLL('libibverbs.so.1')
verbs.ibv_get_device_list.argtypes=[ct.POINTER(ct.c_int)]
verbs.ibv_get_device_list.restype=ct.POINTER(ct.c_void_p)
verbs.ibv_free_device_list.argtypes=[ct.POINTER(ct.c_void_p)]
verbs.ibv_get_device_name.argtypes=[ct.c_void_p]
verbs.ibv_get_device_name.restype=ct.c_char_p
verbs.ibv_open_device.argtypes=[ct.c_void_p]
verbs.ibv_open_device.restype=ct.c_void_p
verbs.ibv_close_device.argtypes=[ct.c_void_p]
verbs.ibv_close_device.restype=ct.c_int
count=ct.c_int()
devices=verbs.ibv_get_device_list(ct.byref(count))
assert devices and 2<=count.value<=32,'rdma_enumeration_failed'
opened=[]
wanted=set(sys.argv[1].split(','))
try:
    names=[verbs.ibv_get_device_name(devices[i]).decode() for i in range(count.value)]
    assert wanted==set(names),'selected_rdma_devices_missing'
    for index,name in enumerate(names):
        if name not in wanted: continue
        context=verbs.ibv_open_device(devices[index])
        assert context,'selected_rdma_device_open_failed'
        assert verbs.ibv_close_device(context)==0,'selected_rdma_device_close_failed'
        opened.append(name)
finally:
    verbs.ibv_free_device_list(devices)
Path('/opt/arcvexa/run/scripts/rdma-probe.json').write_text(json.dumps(dict(provider_load_passed=True,enumerated_devices=names,opened_devices=opened)))
'''
            run(execute + ["90", "python", "-c", probe, ",".join("hrn5_" + str(device) for device in rdma_ids)], timeout=120)
            result["rdma_probe"] = json.loads((data / "scripts/rdma-probe.json").read_text())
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
