"""Remote components of the minimal EP16 hardware test."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys


def rootinfo():
    original = Path(os.environ.get("TILEXR_UDMA_ROOTINFO_PATH") or "/etc/hccl_rootinfo.json")
    document = json.loads(original.read_text())
    eids = []

    def filter_legacy_addresses(node):
        if isinstance(node, list):
            kept = []
            for value in node:
                if isinstance(value, dict) and "backup_addr" in value and value.get("addr_type") != "EID":
                    if ipaddress.ip_address(value["addr"]).version == 4:
                        continue
                filter_legacy_addresses(value)
                kept.append(value)
            node[:] = kept
        elif isinstance(node, dict):
            if isinstance(node.get("addr"), str) and re.fullmatch(r"[0-9a-fA-F]{32}", node["addr"]):
                eids.append(node["addr"].lower())
            for child in node.values():
                filter_legacy_addresses(child)

    filter_legacy_addresses(document)
    return document, sorted(set(eids))


def inventory():
    proc = subprocess.run(["npu-smi", "info"], capture_output=True, text=True, timeout=12)
    text = proc.stdout
    idle = sorted(set(map(int, re.findall(r"No running processes found in NPU\s+(\d+)", text))))
    addresses = []
    endpoint = os.environ.get("SSH_CONNECTION", "").split()
    if len(endpoint) == 4 and ipaddress.ip_address(endpoint[2]).version == 4:
        addresses.append(endpoint[2])
    ip = subprocess.run(["ip", "-j", "-4", "addr", "show", "scope", "global"],
                        capture_output=True, text=True, timeout=4)
    if ip.returncode == 0:
        addresses += [address["local"] for item in json.loads(ip.stdout) for address in item["addr_info"]]
    try:
        _, eids = rootinfo()
    except (OSError, ValueError, KeyError):
        eids = []
    return {"exit": proc.returncode, "cards": text.count("Ascend950DT"), "idle": idle,
            "addresses": list(dict.fromkeys(addresses))[:5], "eids": len(eids),
            "eid_digest": hashlib.sha256(" ".join(eids).encode()).hexdigest() if eids else None,
            "boot": Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
            "cann": Path("/usr/local/Ascend/cann-9.2.2/set_env.sh").is_file()}


def build(path):
    revision = (path / "revision.txt").read_text().strip()
    assert revision == "57848da6ff1f2e6e1b7034ce9ba8fd0d7020abe1"
    driver = path / "driver-link/lib64"
    driver.mkdir(parents=True)
    (driver / "driver").symlink_to("/usr/local/Ascend/driver/lib64/driver", target_is_directory=True)
    cmake = ["cmake", "-S", str(path / "source"), "-B", str(path / "build"),
             "-DCMAKE_BUILD_TYPE=Release", "-DBUILD_TESTING=ON", "-DTILEXR_BUILD_UNITEST=OFF",
             "-DTILEXR_BUILD_COMBINE_HT=ON", "-DTILEXR_COMBINE_HT_SIM_SEND=OFF",
             "-DTILEXR_COMBINE_HT_SST_FP32=OFF", "-DASCEND_DRIVER_PATH=" + str(driver.parent)]
    commands = [("configure", cmake, 80), ("build", ["cmake", "--build", str(path / "build"), "--target",
                                                    "tilexr_combine_ht_test", "-j6"], 390)]
    for stage, command, deadline in commands:
        with (path / (stage + ".log")).open("w") as log:
            proc = subprocess.run(["bash", "-c", 'source /usr/local/Ascend/cann-9.2.2/set_env.sh && exec "$@"', "--",
                                   *command], stdout=log, stderr=subprocess.STDOUT, timeout=deadline)
        if proc.returncode:
            return {"stage": stage, "exit": proc.returncode, "log_dir": str(path)}
    return {"stage": "built", "log_dir": str(path)}


def rebuild_fixture(path, timed=False):
    source = path / "source/tests/moonep_combine_ht/pipeline_integration.h"
    original = source.read_text()
    edits = (("workspace(layout.workspace_bytes + 1024)", "workspace(layout.workspace_bytes + 512)"),
             ("static_cast<uint8_t *>(workspace.data) + 512,", "static_cast<uint8_t *>(workspace.data),"),
             ("std::fill(image.begin() + 512,", "std::fill(image.begin(),"),
             ("auto *registeredBase = image.data() + 512;", "auto *registeredBase = image.data();"),
             ("Require(std::all_of(bytes->begin(), bytes->begin() + 512, [](uint8_t v) { return v == 0xa5; }),",
              "Require(bytes == &actualWorkspace || std::all_of(bytes->begin(), bytes->begin() + 512, "
              "[](uint8_t v) { return v == 0xa5; }),"))
    candidate = original
    for before, after in edits:
        assert candidate.count(before) == 1
        candidate = candidate.replace(before, after, 1)
    assert candidate.count("actualWorkspace.data() + 512 + ") == 3
    candidate = candidate.replace("actualWorkspace.data() + 512 + ", "actualWorkspace.data() + ")
    if timed:
        timer_edits = (("        for (uint32_t round = 0; round < iterations; ++round) {",
                        "        aclrtEvent start = nullptr, stop = nullptr;\n"
                        "        Check(aclrtCreateEvent(&start), \"start event\");\n"
                        "        Check(aclrtCreateEvent(&stop), \"stop event\");\n"
                        "        for (uint32_t round = 0; round < iterations; ++round) {"),
                       ("            if (complete) {\n                Check(TileXRMoonEpCombineHTPipelineWithOptions",
                        "            Check(aclrtRecordEvent(start, stream), \"start event record\");\n"
                        "            if (complete) {\n                Check(TileXRMoonEpCombineHTPipelineWithOptions"),
                       ("            Check(aclrtSynchronizeStream(stream), \"pipeline completion\");",
                        "            Check(aclrtRecordEvent(stop, stream), \"stop event record\");\n"
                        "            Check(aclrtSynchronizeStream(stream), \"pipeline completion\");\n"
                        "            float elapsedMs = 0.0F;\n"
                        "            Check(aclrtEventElapsedTime(&elapsedMs, start, stop), \"pipeline elapsed\");"),
                       (' << finalPipeline << " correctness=pass\\n";',
                        ' << finalPipeline << " pipeline_us=" << elapsedMs * 1000.0F << " correctness=pass\\n";'),
                       ("        Check(TileXRUDMAUnregister(comm, registration), \"workspace unregister\");",
                        "        Check(aclrtDestroyEvent(start), \"start event destroy\");\n"
                        "        Check(aclrtDestroyEvent(stop), \"stop event destroy\");\n"
                        "        Check(TileXRUDMAUnregister(comm, registration), \"workspace unregister\");"))
        for before, after in timer_edits:
            assert candidate.count(before) == 1
            candidate = candidate.replace(before, after, 1)
    source.write_text(candidate)
    try:
        with (path / "build-workspace-base.log").open("w") as log:
            proc = subprocess.run(["bash", "-c", 'source /usr/local/Ascend/cann-9.2.2/set_env.sh && exec "$@"', "--",
                                   "cmake", "--build", str(path / "build"), "--target", "tilexr_combine_ht_test", "-j2"],
                                  stdout=log, stderr=subprocess.STDOUT, timeout=130)
        return {"stage": "fixture_built" if proc.returncode == 0 else "fixture_build", "exit": proc.returncode}
    finally:
        source.write_text(original)


def stage_pipeline_object(path):
    name = "tilexr_moonep_combine_ht_kernel.o"
    source = path / "build/src/moonep/combine_ht/tilexr/kernels" / name
    target = path / "build/src/ep/combine_ht/tilexr/kernels" / name
    content = source.read_bytes()
    digest = hashlib.sha256(content).hexdigest()
    if target.exists():
        return {"stage": "already_staged" if target.read_bytes() == content else "object_hash_mismatch",
                "sha256": digest}
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("xb") as stream:
        stream.write(content)
    return {"stage": "object_staged", "sha256": digest}


def launch(path, node, endpoint, attempt):
    document, eids = rootinfo()
    assert len(eids) >= 8
    logs = path if attempt == "first" else path / attempt
    logs.mkdir(exist_ok=attempt == "first")
    info = logs / "rootinfo-eid.json"
    with os.fdopen(os.open(info, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as stream:
        json.dump(document, stream)
    env = dict(os.environ, TILEXR_COMM_ID=endpoint, TILEXR_UDMA_ROOTINFO_PATH=str(info),
               TILEXR_UDMA_SHARED_QP_COUNT="32", TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT="16")
    executable = path / "build/src/moonep/combine_ht/tilexr_combine_ht_test"
    timed = attempt.startswith("timing")
    tokens = "64" if attempt.startswith("timing-bs64") else "4"

    def run_rank(device):
        rank = node * 8 + device
        args = [str(executable), "--mode", "pipeline", "--world", "16", "--rank", str(rank), "--device", str(device),
                "--tokens", tokens, "--hidden", "128", "--topk", "4", "--chunk", tokens, "--splits", "1",
                "--intra-cores", "8", "--inter-cores", "8", "--reducers", "8", "--final-reduce-pipeline", "1",
                "--final-blocks", "8", "--iterations", "6" if timed else "1", "--domain", "0"]
        log_path = logs / f"rank-{rank}.log"
        with log_path.open("w") as log:
            try:
                proc = subprocess.run(["bash", "-c", 'source /usr/local/Ascend/cann-9.2.2/set_env.sh && exec "$@"',
                                       "--", *args], env=env, stdout=log, stderr=subprocess.STDOUT, timeout=100)
                status = proc.returncode
            except subprocess.TimeoutExpired:
                status = "timeout"
        text = log_path.read_text(errors="replace")
        known = ("communicator", "RootInfo", "workspace registration", "complete pipeline", "pipeline completion",
                 "pipeline stage status", "gateway status", "pipeline partial", "returned payload", "pipeline output",
                 "gateway source group/order", "leading guard", "trailing guard", "507035", "pipeline elapsed")
        result = {"rank": rank, "exit": status, "passed": status == 0 and "correctness=pass" in text,
                  "markers": [marker for marker in known if marker in text]}
        if timed:
            result["us"] = [float(value) for value in re.findall(r"pipeline_us=([\d.eE+\-]+) correctness=pass", text)]
            result["passed"] = result["passed"] and len(result["us"]) == 6 and all(v > 0 for v in result["us"])
        return result

    with ThreadPoolExecutor(8) as executor:
        return {"log_dir": str(logs), "ranks": list(executor.map(run_rank, range(8)))}


def listen():
    with socket.socket() as connection:
        connection.bind(("0.0.0.0", 0))
        connection.listen(3)
        connection.settimeout(23)
        print(connection.getsockname()[1], flush=True)
        while True:
            client, _ = connection.accept()
            with client:
                client.settimeout(2)
                if client.recv(8) == b"tilexr16":
                    client.sendall(b"ok")
                    return


def diagnose(path):
    text = (path / "rank-0.log").read_text(errors="replace")
    patterns = {"socket_bind": r"Server side bind \d+ failed", "socket_listen": r"Server side listen \d+ failed",
                "socket_accept": r"Accept Failed", "connection": r"Connection refused|connect failed",
                "rootinfo": r"RootInfo preparation failed", "udma_init": r"UDMA init failed",
                "udma_qp": r"(?:jetty|QP).*(?:failed|error)", "workspace": r"workspace registration",
                "communicator": r"\bcommunicator\b"}
    pipeline = re.findall(r"(?m)^complete pipeline:\s*(-?\d+)\s*$", text)
    diagnostic = [(label, len(re.findall(pattern, text, re.I))) for label, pattern in (
        ("fullmesh_unavailable", r"fullmesh registration unavailable|fullmesh.*not support"),
        ("kernel_registration", r"register(?:ing|ed)? (?:kernel|function)|rtDevBinaryRegister|rtFunctionRegister"),
        ("launch_runtime", r"rtKernelLaunchWithFlagV2 failed"),
        ("object_missing", r"kernel (?:object|binary).*not found|cannot open.*kernel|failed to open kernel binary"),
        ("runtime_failed", r"rtKernelLaunchWithFlagV2 failed, ret=\d+"))]
    return {"markers": [name for name, pattern in patterns.items() if re.search(pattern, text, re.I)],
            "pipeline_codes": list(map(int, pipeline)), "diagnostics": [item for item in diagnostic if item[1]],
            "return_codes": [int(value) for value in re.findall(r"(?:ret|code)\s*[:=]\s*(-\d+)", text)][-6:]}


action, *args = sys.argv[1:]
if action == "listen":
    listen()
elif action == "connect":
    port, *addresses = args
    for address in addresses:
        try:
            with socket.create_connection((address, int(port)), timeout=2) as connection:
                connection.sendall(b"tilexr16")
                if connection.recv(2) == b"ok":
                    print(address)
                    break
        except OSError:
            continue
elif action == "port":
    with socket.socket() as connection:
        connection.bind((args[0], 0))
        print(json.dumps({"port": connection.getsockname()[1]}))
elif action == "diagnose":
    print(json.dumps(diagnose(Path(args[0]))))
else:
    try:
        if action == "probe":
            result = inventory()
        elif action == "build":
            result = build(Path(args[0]))
        elif action == "rebuild_fixture":
            result = rebuild_fixture(Path(args[0]), "timing" in args[1:])
        elif action == "stage_object":
            result = stage_pipeline_object(Path(args[0]))
        else:
            result = launch(Path(args[0]), int(args[1]), args[2], args[3])
        print(json.dumps(result, separators=(",", ":")))
    except (OSError, ValueError, AssertionError, subprocess.TimeoutExpired) as error:
        print(json.dumps({"stage": action, "error": type(error).__name__}))
