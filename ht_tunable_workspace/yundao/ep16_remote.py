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


def instrument_kernel(original):
    boundaries = (
        ("result = gather.StepPeers(", "send.config.waitIterations, writer, local.profiling != nullptr);"),
        ("const uint32_t sent = drainGatherFirst ?", "writer, local.profiling != nullptr);"),
        ("result = TileXREpHt::ReturnLocalChunkPeers(", "chunk, back);"),
        ("const uint32_t drained = back.DrainPeers(", "begin, end);"),
        ("TileXREpHt::InterServerSendDevice::Run(", "core - intraCores, pipe, writer);"),
        ("const uint32_t result = GatewayReduce::Run(view, pipe, writer, local.profiling != nullptr);", ";"),
        ("TileXREpHt::FinalReduceDevice::Run(", "finalBlocks, pipe, writer);"),
    )
    lower = original.index("inline void RunPipelineProducer(")
    upper = original.index("inline void RunPipelineFence(")
    body = original[lower:upper]
    for index, (start, stop) in enumerate(boundaries):
        assert body.count(start) == 1
        begin = body.index(start)
        end = begin + len(start) if start.endswith(";") else body.index(stop, begin) + len(stop)
        marker = 700000 + index * 2
        line_start = body.rfind("\n", 0, begin) + 1
        indent = body[line_start:begin]
        assert not indent.strip()
        body = (body[:begin] + f"writer.RecordAt({marker}, GetSystemCycle());\n{indent}" + body[begin:end] +
                f"\n{indent}writer.RecordAt({marker+1}, GetSystemCycle());" + body[end:])
    return original[:lower] + body + original[upper:]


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


def build(path, output="build", profile=False):
    revision = (path / "revision.txt").read_text().strip()
    assert revision == "57848da6ff1f2e6e1b7034ce9ba8fd0d7020abe1"
    driver = path / "driver-link/lib64"
    if not driver.is_dir():
        driver.mkdir(parents=True)
        (driver / "driver").symlink_to("/usr/local/Ascend/driver/lib64/driver", target_is_directory=True)
    cmake = ["cmake", "-S", str(path / "source"), "-B", str(path / output),
             "-DCMAKE_BUILD_TYPE=Release", "-DBUILD_TESTING=ON", "-DTILEXR_BUILD_UNITEST=OFF",
             "-DTILEXR_BUILD_COMBINE_HT=ON", "-DTILEXR_COMBINE_HT_SIM_SEND=OFF",
             "-DTILEXR_COMBINE_HT_SST_FP32=OFF", "-DASCEND_DRIVER_PATH=" + str(driver.parent)]
    if profile:
        cmake.append("-DTILEXR_ENABLE_PROFILING=ON")
    commands = [("configure", cmake, 80), ("build", ["cmake", "--build", str(path / output), "--target",
                                                    "tilexr_combine_ht_test", "-j6"], 390)]
    for stage, command, deadline in commands:
        with (path / (("profile-" if profile else "") + stage + ".log")).open("w") as log:
            proc = subprocess.run(["bash", "-c", 'source /usr/local/Ascend/cann-9.2.2/set_env.sh && exec "$@"', "--",
                                   *command], stdout=log, stderr=subprocess.STDOUT, timeout=deadline)
        if proc.returncode:
            return {"stage": stage, "exit": proc.returncode, "log_dir": str(path)}
    return {"stage": "built", "log_dir": str(path)}


def instrument_host(original):
    signature = 'extern "C" int TileXRMoonEpCombineHTPipelineWithOptions('
    preamble = '''#include <acl/acl_rt.h>
namespace {
thread_local aclrtEvent prepareEnd = nullptr;
thread_local aclrtEvent kernelEnd = nullptr;
}
extern "C" void TileXRTestPipelineEvents(aclrtEvent prepare, aclrtEvent kernel)
{
    prepareEnd = prepare;
    kernelEnd = kernel;
}
'''
    assert original.count(signature) == 1
    source = original.replace(signature, preamble + signature, 1)
    begin = '    static TileXRMoonEp::KernelRegistrationState combined;'
    end = '    return ret ? ret : LaunchFence(*layout, *b, comm, stream);'
    assert source.count(begin) == source.count(end) == 1
    source = source.replace(begin, '''    if (prepareEnd && aclrtRecordEvent(prepareEnd, static_cast<aclrtStream>(stream)) != ACL_SUCCESS) {
        return TileXR::TILEXR_ERROR_MKIRT;
    }
''' + begin, 1)
    return source.replace(end, '''    if (!ret && kernelEnd && aclrtRecordEvent(kernelEnd, static_cast<aclrtStream>(stream)) != ACL_SUCCESS) {
        return TileXR::TILEXR_ERROR_MKIRT;
    }
''' + end, 1)


def rebuild_fixture(path, timed=False, profiled=False, compare=False):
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
    if profiled:
        before = "            Check(aclrtRecordEvent(start, stream), \"start event record\");"
        extra = """            TileXR::Profiling::AclCapture capture;
            TileXR::Profiling::CaptureConfig captureConfig;
            captureConfig.rank = c.rank;
            captureConfig.logicalStreamCount = mainBlocks;
            captureConfig.recordsPerStream = 8192;
            Require(bool(capture.Initialize(captureConfig, stream)), "pipeline capture initialize");
            b.profiling = capture.DeviceArgs();
"""
        assert candidate.count(before) == 1
        candidate = candidate.replace(before, extra + before, 1)
        before = '            std::cout << "world="'
        extra = """            const std::string file = std::string(std::getenv("TILEXR_TEST_PROFILE_DIR")) + "/rank-" +
                std::to_string(c.rank) + ".round-" + std::to_string(round) + ".records";
            Require(bool(capture.Save(file)), "pipeline capture save");
            Require(bool(capture.Close()), "pipeline capture close");
"""
        assert candidate.count(before) == 1
        candidate = candidate.replace(before, extra + before, 1)
    if compare:
        edits = (('#pragma once', '#pragma once\n\nextern "C" void TileXRTestPipelineEvents(aclrtEvent, aclrtEvent);'),
                 ('        for (uint32_t round = 0;', '''        aclrtEvent prepareEnd = nullptr, kernelEnd = nullptr;
        Check(aclrtCreateEvent(&prepareEnd), "prepare end event");
        Check(aclrtCreateEvent(&kernelEnd), "kernel end event");
        TileXRTestPipelineEvents(prepareEnd, kernelEnd);
        for (uint32_t round = 0;'''),
                 ('            b.profiling = capture.DeviceArgs();', '''            const bool profiling = round % 4 == 1 || round % 4 == 2;
            b.profiling = profiling ? capture.DeviceArgs() : nullptr;'''),
                 ('            const std::string file = ', '''            float prepareMs = 0.0F, kernelMs = 0.0F, fenceMs = 0.0F;
            Check(aclrtEventElapsedTime(&prepareMs, start, prepareEnd), "prepare elapsed");
            Check(aclrtEventElapsedTime(&kernelMs, prepareEnd, kernelEnd), "kernel elapsed");
            Check(aclrtEventElapsedTime(&fenceMs, kernelEnd, stop), "fence elapsed");
            std::cout << "pipeline_segments " << round << ' ' << profiling << ' ' << prepareMs * 1000.0F
                      << ' ' << kernelMs * 1000.0F << ' ' << fenceMs * 1000.0F << '\\n';
            const std::string file = '''),
                 ('            const std::string file = std::string(std::getenv("TILEXR_TEST_PROFILE_DIR")) + "/rank-" +\n'
                  '                std::to_string(c.rank) + ".round-" + std::to_string(round) + ".records";\n'
                  '            Require(bool(capture.Save(file)), "pipeline capture save");\n', ''),
                 ('        Check(aclrtDestroyEvent(start),', '''        TileXRTestPipelineEvents(nullptr, nullptr);
        Check(aclrtDestroyEvent(prepareEnd), "prepare end event destroy");
        Check(aclrtDestroyEvent(kernelEnd), "kernel end event destroy");
        Check(aclrtDestroyEvent(start),'''))
        for before, after in edits:
            assert candidate.count(before) == 1
            candidate = candidate.replace(before, after, 1)
    source.write_text(candidate)
    try:
        if profiled:
            kernel = path / "source/src/moonep/combine_ht/kernels/combine_ht_kernel.h"
            content = kernel.read_text()
            host = path / "source/src/moonep/combine_ht/host/combine_ht_pipeline.cpp"
            host_content = host.read_text()
            output = "profile-comparison-build" if compare else "profile-build"
            kernel.write_text(instrument_kernel(content))
            try:
                if compare:
                    host.write_text(instrument_host(host_content))
                compiled = build(path, output, profile=True)
                if compiled["stage"] != "built":
                    return compiled
                return stage_pipeline_object(path, output)
            finally:
                kernel.write_text(content)
                if compare:
                    host.write_text(host_content)
        with (path / "build-workspace-base.log").open("w") as log:
            proc = subprocess.run(["bash", "-c", 'source /usr/local/Ascend/cann-9.2.2/set_env.sh && exec "$@"', "--",
                                   "cmake", "--build", str(path / "build"), "--target", "tilexr_combine_ht_test", "-j2"],
                                  stdout=log, stderr=subprocess.STDOUT, timeout=130)
        return {"stage": "fixture_built" if proc.returncode == 0 else "fixture_build", "exit": proc.returncode}
    finally:
        source.write_text(original)


def stage_pipeline_object(path, output="build"):
    name = "tilexr_moonep_combine_ht_kernel.o"
    source = path / output / "src/moonep/combine_ht/tilexr/kernels" / name
    target = path / output / "src/ep/combine_ht/tilexr/kernels" / name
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
    profiled = attempt == "timing-bs64-profile"
    compare = attempt == "timing-bs64-profile-check"
    env["TILEXR_TEST_PROFILE_DIR"] = str(logs)
    output = "profile-comparison-build" if compare else "profile-build" if profiled else "build"
    executable = path / output / "src/moonep/combine_ht/tilexr_combine_ht_test"
    timed = attempt.startswith("timing")
    tokens = "64" if attempt.startswith("timing-bs64") else "4"

    def run_rank(device):
        rank = node * 8 + device
        args = [str(executable), "--mode", "pipeline", "--world", "16", "--rank", str(rank), "--device", str(device),
                "--tokens", tokens, "--hidden", "128", "--topk", "4", "--chunk", tokens, "--splits", "1",
                "--intra-cores", "8", "--inter-cores", "8", "--reducers", "8", "--final-reduce-pipeline", "1",
                "--final-blocks", "8", "--iterations", "12" if compare else "6" if timed else "1", "--domain", "0"]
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
            result["passed"] = result["passed"] and len(result["us"]) == (12 if compare else 6) and all(v > 0 for v in result["us"])
        if compare:
            result["segments"] = [[float(value) for value in row.split()] for row in
                                  re.findall(r"(?m)^pipeline_segments ([\d.eE+\- ]+)$", text)]
            result["passed"] = result["passed"] and len(result["segments"]) == 12
        return result

    with ThreadPoolExecutor(8) as executor:
        result = {"log_dir": str(logs), "ranks": list(executor.map(run_rank, range(8)))}
    if profiled and all(rank["passed"] for rank in result["ranks"]):
        result["profile"] = read_profile(path, logs, node)
    return result


def read_profile(path, logs, node):
    sys.path.insert(0, str(path / "source/tools/profiling/python"))
    from tilexr_profiling.records import load_record_files

    stage_lanes = {"gather": (0, 8, (0, 1)), "local_return": (0, 8, (2, 3)),
                   "inter_server_send": (8, 16, (4,)), "gateway_reduce": (16, 24, (5,)),
                   "final_reduce": (24, 32, (6,))}
    rounds = {stage: [] for stage in stage_lanes}
    for iteration in range(1, 6):
        samples = {stage: [] for stage in rounds}
        for rank in range(node * 8, node * 8 + 8):
            (capture,) = load_record_files([logs / f"rank-{rank}.round-{iteration}.records"])
            assert len(capture.streams) == 32
            for stream in capture.streams:
                assert stream.complete and not stream.overflow and stream.dropped_count == 0
                lane = stream.id & 0xffff
                marks = {record.event_id: record.timestamp for record in stream.records if 700000 <= record.event_id < 700014}
                for stage, (first, last, indices) in stage_lanes.items():
                    if first <= lane < last:
                        durations = [marks[700001 + 2*i] - marks[700000 + 2*i] for i in indices]
                        assert all(value > 0 for value in durations)
                        samples[stage].append(sum(durations))
        for stage, values in samples.items():
            assert len(values) == 64
            rounds[stage].append(max(values))
    return rounds


def profile_envelopes(path, node):
    """Match each saved rank's ACL elapsed time to its own device markers."""
    sys.path.insert(0, str(path / "source/tools/profiling/python"))
    from tilexr_profiling.records import load_record_files

    logs = path / "timing-bs64-profile"
    rows = [[] for _ in range(5)]
    for rank in range(node * 8, node * 8 + 8):
        text = (logs / f"rank-{rank}.log").read_text(errors="replace")
        times = re.findall(r"round=(\d+) .*?pipeline_us=([\d.eE+\-]+) correctness=pass", text)
        assert [int(round_) for round_, _ in times] == list(range(6))
        for iteration, elapsed in times[1:]:
            (capture,) = load_record_files([logs / f"rank-{rank}.round-{iteration}.records"])
            assert len(capture.streams) == 32
            marker_ranges = []
            for stream in capture.streams:
                assert stream.complete and not stream.overflow and stream.dropped_count == 0
                lane = stream.id & 0xffff
                indices = (0, 1, 2, 3) if lane < 8 else (4,) if lane < 16 else (5,) if lane < 24 else (6,)
                marks = {record.event_id: record.timestamp for record in stream.records}
                for index in indices:
                    start, stop = marks[700000 + 2*index], marks[700001 + 2*index]
                    assert stop >= start
                    marker_ranges.append((start, stop))
            rows[int(iteration) - 1].append({"rank": rank, "acl_us": float(elapsed), "marker_span_ticks":
                                            max(stop for _, stop in marker_ranges) - min(start for start, _ in marker_ranges)})
    return [max(round_, key=lambda row: row["acl_us"]) for round_ in rows]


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
            result = rebuild_fixture(Path(args[0]), "timing" in args[1:], "profile" in args[1:], "compare" in args[1:])
        elif action == "stage_object":
            result = stage_pipeline_object(Path(args[0]))
        elif action == "profile_envelopes":
            result = profile_envelopes(Path(args[0]), int(args[1]))
        else:
            result = launch(Path(args[0]), int(args[1]), args[2], args[3])
        print(json.dumps(result, separators=(",", ":")))
    except (OSError, ValueError, AssertionError, subprocess.TimeoutExpired) as error:
        print(json.dumps({"stage": action, "error": type(error).__name__}))
