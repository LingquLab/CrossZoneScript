"""查询当前测试的 CCU 控制状态；只创建临时查询引用，不提交数据或恢复任务。"""

import base64
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import sys


params = json.loads(PARAMETERS)
host = socket.gethostname()
if host != params["target_host_name"]:
    print(json.dumps({"operation": "CCU query skipped", "hostName": host,
                      "deviceWorkloadsStarted": False}))
    sys.exit(0)
source = Path(params["source_template"].replace("{host}", host)).resolve(strict=True)
base = Path("/home/c00996840/ai/TileXR").resolve(strict=True)
assert source.is_relative_to(base)
devices = params["devices"]
assert devices == [2, 3] and params["mission_id"] == 6
assert isinstance(params["cke_start"], int) and 1 <= params["cke_start"] <= 65456
assert re.fullmatch(r"ccu-read-[a-z0-9-]{1,60}", params["run_id"])
assert subprocess.check_output(["git", "-C", str(source), "rev-parse", "HEAD"],
                               text=True, timeout=10).strip() == params["source_commit"]
run = base / "run" / params["run_id"] / host
run.mkdir(parents=True, exist_ok=False)
report = {"operation": "Query existing CCU mission and handshake registers",
          "hostName": host, "sourceCommit": params["source_commit"], "devices": devices,
          "deviceWorkloadsStarted": False, "instructionsInstalled": False,
          "taskKillOrResetPerformed": False, "logs": str(run), "success": False}
payload = params.get("payload_readback")
if payload is not None:
    assert {"xn_start", "gsa_start", "loop_id", "saved_run"} <= set(payload) <= {"xn_start", "gsa_start", "loop_id", "saved_run", "main_program"}
    assert (payload["xn_start"], payload["gsa_start"], payload["loop_id"]) == (128, 128, 0)
    assert type(payload.get("main_program", False)) is bool
    assert payload["saved_run"] == ("ccu-direct-20261203-chunk4k-r13" if payload.get("main_program") else "ccu-direct-20261203-self-ctp-r9")
    saved_run = source / "run" / payload["saved_run"] / host
    saved_result = json.loads((saved_run / "result.json").read_text())
    assert saved_result.get("commit") == params["source_commit"] and saved_result.get("deviceTestsRun")
    assert saved_result.get("devices") == devices and not saved_result.get("success")
    report["savedRun"] = str(saved_run)
locks = []
children = []
interrupted = False


def stop_query(signum, frame):
    global interrupted
    if not interrupted:
        interrupted = True
        raise InterruptedError(f"query controller received signal {signum}")


for stop_signal in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
    signal.signal(stop_signal, stop_query)


def occupancy(tag):
    rows = []
    for dev in devices:
        p = subprocess.run(["npu-smi", "info", "-t", "proc-mem", "-i", str(dev)],
                           capture_output=True, text=True, timeout=8)
        (run / f"{tag}-{dev}.txt").write_text(p.stdout + p.stderr)
        ids = sorted(set(map(int, re.findall(r"Process id\s*:\s*(\d+)", p.stdout))))
        header = re.search(r"^\s*NPU ID\s*:\s*" + str(dev) + r"\s*$", p.stdout, re.M)
        empty = "No process in device." in p.stdout or "No running processes" in p.stdout
        known = p.returncode == 0 and not p.stderr.strip() and bool(header) and (bool(ids) or empty)
        rows.append({"device": dev, "recognized": bool(known), "pids": ids,
                     "idle": bool(known and empty and not ids)})
    return rows


def summarize_payload(raw):
    """回传操作数间关系；原始 token、地址和寄存器数组只留在绿区。"""
    x, g, loop = raw["xn"], raw["gsa"], raw["loop"]
    assert len(x) == 120 and len(g) == 9 and len(loop) == 32
    if raw.get("mainProgram"):
        return summarize_main_payload(raw)
    pc = ((loop[10] & 1023) << 6) | (loop[9] >> 10)
    start = ((loop[16] & 16383) << 2) | (loop[15] >> 14)
    end = ((loop[15] & 16383) << 2) | (loop[14] >> 14)
    mission = ((loop[17] & 3) << 2) | (loop[16] >> 14)
    stride = (loop[10] >> 10) | (loop[11] << 6) | ((loop[12] & 1023) << 22)
    word = raw["instruction"]
    addresses = x[64:70]
    return {"readReturns": {key: raw[key] for key in ("xnReadRet", "gsaReadRet", "loopReadRet", "loopInstructionReadRet")},
        "groupsRemaining": x[27], "programError": x[2], "packetBytes": x[3],
        "sourceTokenValidBit": (x[4] >> 52) & 1, "zeroGsaIsZero": g[0] == 0,
        "publishedSourceNonzero": [value != 0 for value in addresses],
        "publishedSourceAligned32": [value % 32 == 0 for value in addresses],
        "sourceStrides": [addresses[i + 1] - addresses[i] for i in (0, 1, 3, 4)],
        "sourceParityStride": addresses[3] - addresses[0],
        "sourceGsaMatchesPublished": [g[3 + 2 * i] == addresses[i] for i in range(3)],
        "sourceGsaZero": [g[3 + 2 * i] == 0 for i in range(3)],
        "phase0DestinationRank": x[70], "phase0PacketCount": x[72],
        "phase1PacketCount": x[76],
        "loop": {"missionId": mission, "startInstruction": start, "endInstruction": end,
            "currentInstruction": pc, "addressStride": stride,
            "currentCount": ((loop[14] & 1) << 12) | (loop[13] >> 4),
            "totalCount": (loop[14] >> 1) & 8191,
            "opcode": word[0] & 65535},
        "observation": "static readback after original process exit; original cleanup outcome unchanged"}


def summarize_main_payload(raw):
    x, g = raw["xn"], raw["gsa"]
    nearby = raw["nearbyInstructions"]
    current_index = raw["missionPc"] - raw["nearbyStart"]
    current = nearby[current_index] if raw["nearbyReadRet"] == 0 and 0 <= current_index < len(nearby) else [0, 0, 0, 0]
    wait_instruction = current[0] & 65535 in (0x802, 0x804)
    transfers = []
    for offset, word in enumerate(nearby):
        if raw["nearbyReadRet"] or raw["xnReadRet"] or raw["gsaReadRet"]:
            break
        if word[0] & 65535 != 0x1009:
            continue
        source = ((word[0] >> 48) & 65535) - raw["gsaStart"]
        target = ((word[0] >> 16) & 65535) - raw["gsaStart"]
        token = (word[1] & 65535) - raw["xnStart"]
        length = ((word[1] >> 16) & 65535) - raw["xnStart"]
        assert 0 <= source < 9 and 0 <= target < 9 and 0 <= token < 120 and 0 <= length < 120
        # GSA1 保留 Marker 的本轮 sourcePool+signalOffset；当前固定双卡用例的 signalOffset 为 1904640。
        source_pool = g[1] - 1904640
        transfers.append({"instruction":raw["nearbyStart"] + offset, "sourceGsaOffset":source,
            "sourceOffsetFromMarkerPool":g[source] - source_pool,
            "sourceMatchesPublished":g[source] in x[64:70], "length":x[length],
            "sourceTokenValidBit":(x[token] >> 52) & 1,
            "flags":(word[2] >> 48) & 65535,
            "channelId":(word[1] >> 32) & 65535,
            "completionCke":word[3] & 65535, "completionMask":(word[3] >> 16) & 65535})
    return {"mainProgram":True, "missionPc":raw["missionPc"], "missionEnd":raw["missionEnd"],
        "readReturns":{key:raw[key] for key in ("xnReadRet", "gsaReadRet", "nearbyReadRet")},
        "groupsRemaining":x[27], "programError":x[2], "packetBytes":x[3],
        "waitCke":current[1] & 65535 if wait_instruction else None,
        "waitMask":(current[1] >> 16) & 65535 if wait_instruction else None,
        "nearbyOpcodes":[word[0] & 65535 for word in nearby], "nearbyTransfers":transfers,
        "observation":"static readback after r13 process exit; original cleanup outcome unchanged"}


try:
    ep = subprocess.run(["bash", "-c", "source /usr/local/Ascend/cann-9.2.0/set_env.sh >/dev/null 2>&1 && exec env -0"],
                        capture_output=True, timeout=15)
    assert ep.returncode == 0
    env = {}
    for item in ep.stdout.split(b"\0"):
        if b"=" in item:
            key, value = item.split(b"=", 1)
            key = os.fsdecode(key)
            if not key.startswith("TILEXR_") and key not in ("ASCEND_RT_VISIBLE_DEVICES", "ASCEND_VISIBLE_DEVICES"):
                env[key] = os.fsdecode(value)
    cann = Path("/usr/local/Ascend/cann-9.2.0")
    prefix = source / "install/ccu-direct-20261203"
    libs = [prefix / "lib64", cann / "aarch64-linux/lib64", Path("/usr/local/Ascend/driver/lib64/driver")]
    env["LD_LIBRARY_PATH"] = ":".join([str(p) for p in libs] + [p for p in env.get("LD_LIBRARY_PATH", "").split(":") if p and "/devlib" not in p])
    env["ASCEND_PROCESS_LOG_PATH"] = str(run / "plog")
    # 只检索当前安装树的文本定义；状态值不能仅凭数字套用其他版本的含义。
    seen = set()
    matches = []
    scanned = 0
    remaining = 12 * 1024 * 1024
    roots = [cann / "aarch64-linux/include", cann / "aarch64-linux/pkg_inc",
             Path("/usr/local/Ascend/driver/include"),
             Path("/usr/local/Ascend/driver/kernel/inc")]
    for search_root in roots:
        if not search_root.is_dir():
            continue
        for path in search_root.rglob("*"):
            if remaining <= 0 or scanned >= 1200:
                break
            if not path.is_file() or path.suffix not in (".h", ".hpp", ".c", ".cpp"):
                continue
            if not re.search(r"ccu|mission|error|status|hal_define", path.name, re.I):
                continue
            resolved = str(path.resolve())
            if resolved in seen:
                continue
            seen.add(resolved)
            with path.open("rb") as stream:
                data = stream.read(min(256 * 1024, remaining))
            remaining -= len(data)
            scanned += 1
            for line_number, line in enumerate(data.decode("utf-8", errors="replace").splitlines(), 1):
                if re.search(r"\b0x0*902\b|\b2306\b", line, re.I) and len(matches) < 8:
                    matches.append({"path": str(path), "line": line_number, "text": line[:220]})
    report["installedStatusDefinitionSearch"] = {"filesScanned": scanned,
        "candidates": matches, "interpretation": "candidate definitions only; no mapping inferred without CCU/version context"}
    cpp = run / "query_registers.cpp"
    cpp.write_bytes(base64.b64decode(CPP_SOURCE))
    executable = run / "query_registers"
    includes = [source / "src/comm", source / "include", cann / "aarch64-linux/include",
                cann / "aarch64-linux/pkg_inc", cann / "aarch64-linux/pkg_inc/runtime",
                cann / "aarch64-linux/pkg_inc/runtime/runtime"]
    argv = ["g++", "-std=c++17", "-O2", str(cpp)]
    argv += ["-I" + str(p) for p in includes] + ["-L" + str(p) for p in libs]
    argv += ["-ltile-comm", "-lascendcl", "-lruntime", "-ldl", "-pthread", "-o", str(executable)]
    with (run / "build.log").open("wb") as log:
        built = subprocess.run(argv, env=env, stdout=log, stderr=subprocess.STDOUT, timeout=45)
    assert built.returncode == 0, "query helper compilation failed; inspect build.log"
    report["queryExecutableSha256"] = hashlib.sha256(executable.read_bytes()).hexdigest()
    paths = ["/tmp/tilexr-ccu-host.lock"]
    paths += [f"/tmp/codex-step-v1-npu-{dev}.lock" for dev in devices]
    paths += [f"/tmp/shmem-benchmark-npu-locks/npu-{dev}.lock" for dev in devices]
    for name in paths:
        path = Path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        handle = path.open("a")
        locks.append(handle)
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    report["preOccupancy"] = occupancy("before")
    assert all(row["idle"] for row in report["preOccupancy"]), "device occupied or indeterminate; no query session started"
    results = []
    for dev in devices:
        assert all(row["idle"] for row in occupancy(f"admission-{dev}")), "occupancy changed; no further query"
        with (run / f"query-{dev}.log").open("wb") as log:
            query_argv = [str(executable), str(dev), str(dev), str(params["mission_id"]), str(params["cke_start"])]
            if payload is not None:
                query_argv += ["--payload-readback", str(payload["xn_start"]), str(payload["gsa_start"]), str(payload["loop_id"])]
                if payload.get("main_program"):
                    query_argv += ["--main-program"]
            child = subprocess.Popen(query_argv,
                                     env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
                                     pass_fds=tuple(f.fileno() for f in locks))
            children.append(child)
            try:
                child.wait(timeout=45)
            except subprocess.TimeoutExpired:
                os.killpg(child.pid, signal.SIGTERM)
                try:
                    child.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    report["forcedExit"] = True
                    os.killpg(child.pid, signal.SIGKILL)
                    child.wait(timeout=5)
        lines = (run / f"query-{dev}.log").read_text(errors="replace").splitlines()
        snapshots = [json.loads(line.split(" ", 1)[1]) for line in lines if line.startswith("CCU_REGISTER_QUERY ")]
        failed_cleanup = [line[:200] for line in lines if "cleanup" in line and re.search(r"\bret=-?[1-9]\d*\b", line)]
        api_failures = [line for line in lines if line.startswith("query_api ") and re.search(r"\bret=-?[1-9]\d*\b", line)]
        results.append({"device": dev, "queryPid": child.pid, "exitCode": child.returncode,
                        "snapshots": snapshots, "cleanupNonzero": failed_cleanup[:3],
                        "apiFailures": api_failures[:3],
                        "cleanupExitSeen": "query_exit original=0 cleanup=0" in lines})
        if payload is not None:
            raw_payload = [json.loads(line.split(" ", 1)[1]) for line in lines if line.startswith("CCU_PAYLOAD_QUERY ")]
            assert len(raw_payload) == 1, "missing payload readback"
            results[-1]["payloadReadback"] = summarize_payload(raw_payload[0])
        report["queries"] = results
        (run / "result.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        assert child.returncode == 0 and len(snapshots) == 1 and not failed_cleanup and results[-1]["cleanupExitSeen"], "query or its reference cleanup failed"
    report["postOccupancy"] = occupancy("after")
    report["success"] = len(results) == 2 and not report.get("forcedExit")
except Exception as exc:
    report.update(errorClass=type(exc).__name__, detail=str(exc)[:250])
finally:
    for child in children:
        if child.poll() is None:
            os.killpg(child.pid, signal.SIGTERM)
            try:
                child.wait(timeout=15)
            except subprocess.TimeoutExpired:
                report["forcedExit"] = True
                os.killpg(child.pid, signal.SIGKILL)
                child.wait(timeout=5)
    for handle in reversed(locks):
        handle.close()
    report["remainingQueryPids"] = [child.pid for child in children if child.poll() is None]
    report["lockDescriptorsClosed"] = True
    (run / "result.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(report, ensure_ascii=False))
sys.exit(0 if report["success"] else 1)
