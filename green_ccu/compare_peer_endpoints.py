"""复用已保存的双卡控制器，仅显式切换 peer 端点路径并保存独立结果。"""

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys


def prepare_controller(original, run_id, commit, source_stem, source_node, remove_rootinfo=False, capture_failure=False):
    """保留原控制器的设备、用例和清理，只改变路由开关与结果目录。"""
    expected_hash = "9e947cd27feeab729f3f29f1ae32602262fcfc5d3b7b9431becaeb22a9d2a89d"
    assert hashlib.sha256(original.encode()).hexdigest() == expected_hash, "saved controller changed; inspect before running"
    assert original.count("env.update(") == 1
    assert "TILEXR_CCU_DIRECT_FORCE_PEER_ENDPOINTS" not in original
    old_id = "ccu-direct-20261203-diagnostic-r4"
    assert original.count(old_id) == 1
    updated = original.replace(old_id, run_id).replace(
        "env.update(", "env.update(TILEXR_CCU_DIRECT_FORCE_PEER_ENDPOINTS='1',", 1)
    assert updated.count("5ff74887831c74753f172a65dbacfcb5f0acd33a") == 1
    assert updated.count("ccu-route-log-5ff74887") == 1
    updated = updated.replace("5ff74887831c74753f172a65dbacfcb5f0acd33a", commit).replace(
        "ccu-route-log-5ff74887", source_stem)
    assert updated.count("/socket.gethostname()/'source'") == 1
    updated = updated.replace("/socket.gethostname()/'source'", "/" + repr(source_node) + "/'source'")
    if remove_rootinfo:
        remove_at = "    with socket.socket() as port:"
        restore_at = "        report['rootinfoUnchanged']="
        assert updated.count(remove_at) == updated.count(restore_at) == 1
        updated = updated.replace(remove_at, "    _remove_experiment_rootinfo(rootinfo, run)\n" + remove_at)
        updated = updated.replace(restore_at, "        _restore_experiment_rootinfo()\n" + restore_at)
    if capture_failure:
        build_at = "    paths=['/tmp/tilexr-ccu-host.lock']"
        launch_at = "    report['stage']='running';save()"
        assert updated.count(build_at) == updated.count(launch_at) == 1
        updated = updated.replace(build_at, "    _observer_binary=_build_failure_observer(root,prefix,run,env,SOURCE_EXECUTION,SOURCE_CHUNK_BYTES)\n" + build_at)
        updated = updated.replace(launch_at, "    binary=_observer_binary\n" + launch_at)
    compile(updated, "peer-endpoints.remote.py", "exec")
    return updated


parser = argparse.ArgumentParser(description="固定 63 的 2/3 卡，只显式启用既有 peer 端点路径；默认不执行测试。")
parser.add_argument("--args-file", type=Path, required=True, help="Bridge 参数：run_id、candidate_commit、source_stem 与 force_peer_endpoints=true；backup_and_remove_rootinfo、capture_failure_operands 均默认 false；source_execution 默认 native_loop；source_transfer_chunk_bytes 默认 0 不拆分，仅 main 对照可显式设为 4096。")
params = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
required = {"run_id", "force_peer_endpoints", "candidate_commit", "source_stem"}
assert required <= set(params) <= required | {"source_node", "backup_and_remove_rootinfo", "capture_failure_operands", "source_execution", "source_transfer_chunk_bytes"}
assert params["force_peer_endpoints"] is True, "experiment requires the explicit route switch"
run_id = params["run_id"]
assert re.fullmatch(r"ccu-direct-20261203-(?:peer-endpoints|self-ctp|no-rootinfo|operands|main-source|chunk4k)-r[1-9][0-9]{0,2}", run_id)
remove_rootinfo = params.get("backup_and_remove_rootinfo", False)
assert isinstance(remove_rootinfo, bool)
capture_failure = params.get("capture_failure_operands", False)
assert isinstance(capture_failure, bool) and not (capture_failure and remove_rootinfo)
source_execution = params.get("source_execution", "native_loop")
assert source_execution in ("native_loop", "main")
assert source_execution == "native_loop" or capture_failure
chunk_bytes = params.get("source_transfer_chunk_bytes", 0)
assert type(chunk_bytes) is int and chunk_bytes in (0, 4096)
assert not chunk_bytes or source_execution == "main"
commit, source_stem = params["candidate_commit"], params["source_stem"]
source_node = params.get("source_node", "B01-CPU2")
assert source_node in ("B01-CPU1", "B01-CPU2")
assert re.fullmatch(r"[0-9a-f]{40}", commit) and re.fullmatch(r"ccu-[a-z0-9-]{1,60}", source_stem)
state = Path.cwd()
stem = state / run_id
assert not stem.with_suffix(".remote.py").exists(), "run identity already used; do not replay"
original = (state / "green63-ccu-wait-status-r4.remote.py").read_text(encoding="utf-8")
if capture_failure:
    assert commit == "aa1db109b05620a7c72af4b9e370ef4748c91ed2"
updated = prepare_controller(original, run_id, commit, source_stem, source_node, remove_rootinfo, capture_failure)
stem.with_suffix(".remote.py").write_text(updated, encoding="utf-8")

# 原控制器仍按原约定输出全部证据。这里只在退出后读取本轮日志，补充实际路径字段。
collector = r'''
import json, re, socket
from pathlib import Path
if socket.gethostname() == 'B01-CPU2':
    source = Path(SOURCE_PATH)
    run = source / 'run' / RUN_ID / 'B01-CPU2'
    ranks = []
    for rank in (0, 1):
        path = run / ('rank%d.log' % rank)
        lines = path.read_text(errors='replace').splitlines() if path.is_file() and path.stat().st_size <= 1048576 else []
        endpoints = []
        for line in lines:
            if 'TileXRDirectCcuTrace peerEndpoint created' in line:
                endpoints.append({key:int(value) for key,value in re.findall(r'\b(rank|peerRank|peerDevice|endpointDieId|ccuDieId|crossDieCqe)=([0-9]+)', line)})
        ranks.append({'rank':rank, 'endpointCreation':endpoints[:4],
                      'sourceExecution':[json.loads(line.split(' ',1)[1]) for line in lines if line.startswith('ccu_source_execution ')][:2],
                      'transferChunks':[json.loads(line.split(' ',1)[1]) for line in lines if line.startswith('ccu_transfer_chunk ')][:2],
                      'failureOperands':[json.loads(line.split(' ',1)[1]) for line in lines if line.startswith('ccu_failure_operands ')][:1],
                      'taskExceptions':[json.loads(line.split(' ',1)[1]) for line in lines if line.startswith('ccu_task_exception ')][:2],
                      'peerEndpointImports':sum('peerEndpoint imported' in line for line in lines),
                      'legacyChannelExports':sum('endpointRoute channelRoute' in line for line in lines),
                      'resourceChannelInstalls':sum('relay resourceChannel ' in line for line in lines),
                      'waitErrorStatuses':[{key:int(value) for key,value in re.findall(r'\b(rank|epoch|ret|deviceStatus|executionError)=(-?[0-9]+)', line)} for line in lines if line.startswith('routed_wait_error ')][:2],
                      'cleanupMarkers':[line[:180] for line in lines if line.startswith(('routed_context_cleanup ', 'routed_exit '))][:3]})
    print(json.dumps({'operation':'Read forced peer endpoint experiment route','hostName':'B01-CPU2','ranks':ranks,'logs':str(run)}))
'''
remote = "RUN_ID = " + repr(run_id) + "\n"
remote += "SOURCE_PATH = " + repr("/home/c00996840/ai/TileXR/build/" + source_stem + "/" + source_node + "/source") + "\n"
remote += "import json, socket, subprocess\nif socket.gethostname() == 'B01-CPU1':\n    print(json.dumps({'operation':'Peer endpoint experiment skipped','hostName':'B01-CPU1','deviceTestsRun':False}))\n    raise SystemExit(0)\nassert socket.gethostname() == 'B01-CPU2', 'unexpected host'\nassert subprocess.check_output(['git', '-C', '/home/c00996840/ai/TileXR/build/ccu-route-log-5ff74887/B01-CPU2/source', 'rev-parse', 'HEAD'], text=True, timeout=10).strip() == '5ff74887831c74753f172a65dbacfcb5f0acd33a'\n"
remote = remote.replace("'/home/c00996840/ai/TileXR/build/ccu-route-log-5ff74887/B01-CPU2/source'", "SOURCE_PATH").replace(
    "'5ff74887831c74753f172a65dbacfcb5f0acd33a'", repr(commit))
if remove_rootinfo:
    remote += (Path(__file__).resolve().parent / "rootinfo_experiment_remote.py").read_text(encoding="utf-8") + "\n"
if capture_failure:
    remote += "SOURCE_EXECUTION = " + repr(source_execution) + "\n"
    remote += "SOURCE_CHUNK_BYTES = " + repr(chunk_bytes) + "\n"
    remote += "FAILURE_OBSERVER_SOURCE = " + repr(base64.b64encode((Path(__file__).resolve().parent / "failure_observer.h").read_bytes()).decode()) + "\n"
    remote += (Path(__file__).resolve().parent / "failure_observer_remote.py").read_text(encoding="utf-8") + "\n"
remote += "_saved_controller = " + repr(updated) + "\n"
remote += "_controller_code = 0\ntry:\n    exec(compile(_saved_controller, 'peer-endpoints.remote.py', 'exec'))\nexcept SystemExit as _exit:\n    _controller_code = _exit.code or 0\n"
if remove_rootinfo:
    remote += "finally:\n    _restore_experiment_rootinfo()\n"
remote += collector + "\nraise SystemExit(_controller_code)\n"
compile(remote, "peer-endpoints-dispatch.remote.py", "exec")
entry = Path("D:/cross_zone/TileXR-pr252/tools/tssh/tssh.cmd")
system = Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32"
env = dict(os.environ)
env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env.get("PATH", "")
argv = [str(system / "cmd.exe"), "/d", "/c", str(entry), "-C", "ccu-direct-18-63",
        "-c", str(state / "ccu-direct-clusters.json"), "-j", "2", "-I",
        "--connect-timeout", "8", "--timeout", "270", "--ssh", str(system / "OpenSSH/ssh.exe"),
        "--", "python3", "-"]
result = subprocess.run(argv, input=remote.encode(), capture_output=True, env=env, timeout=290)
stem.with_suffix(".stdout.log").write_bytes(result.stdout)
stem.with_suffix(".stderr.log").write_bytes(result.stderr)
rows = []
for line in result.stdout.decode("utf-8", errors="replace").splitlines():
    at = line.find("{")
    if at < 0:
        continue
    try:
        row = json.loads(line[at:])
    except json.JSONDecodeError:
        continue
    if isinstance(row, dict) and row.get("hostName") in ("B01-CPU1", "B01-CPU2"):
        rows.append(row)
reports = [row for row in rows if row.get("hostName") == "B01-CPU2"
           and row.get("operation") != "Read forced peer endpoint experiment route"]
route = next((row for row in rows if row.get("operation") == "Read forced peer endpoint experiment route"), {})
assert len(reports) == 1, "missing or ambiguous controller evidence; inspect saved transport logs"
target = reports[0]
route_verified = len(route.get("ranks", [])) == 2 and all(
    any(endpoint.get("peerRank") != rank["rank"] for endpoint in rank["endpointCreation"])
    and rank["peerEndpointImports"] >= 1 for rank in route["ranks"])
source_verified = source_execution == "native_loop" or (len(route.get("ranks", [])) == 2 and all(
    len(rank["sourceExecution"]) == 1 and rank["sourceExecution"][0] == {"mode":"main", "nativeLoopInstructions":0}
    for rank in route["ranks"]))
chunk_verified = not chunk_bytes or (len(route.get("ranks", [])) == 2 and all(
    rank["transferChunks"] == [{"chunkBytes":4096, "packetBytes":28672, "chunksPerPacket":7, "completionPerChunk":True}]
    for rank in route["ranks"]))
ok = (result.returncode == 0 and target.get("success") is True
      and target.get("cleanupConfirmed") is True and route_verified and source_verified and chunk_verified
      and (not remove_rootinfo or target.get("rootinfoExperiment", {}).get("restored") is True))
full = {"operation":"Peer endpoint path functional validation", "sourceCommit":commit,
        "originalControllerSha256":hashlib.sha256(original.encode()).hexdigest(),
        "forcePeerEndpoints":True, "peerEndpointPathVerified":route_verified, "functionalValidationPassed":ok,
        "transportExitCode":result.returncode, "hosts":rows}
if source_execution == "main":
    full.update(operation="CCU main source dispatch comparison", sourceExecution="main",
        sourceExecutionVerified=source_verified, sourceTransferChunkBytes=chunk_bytes,
        transferChunkingVerified=chunk_verified, unmodifiedCandidatePassed=False)
stem.with_suffix(".full.json").write_text(json.dumps(full, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
summary = {key:value for key,value in full.items() if key != "hosts"}
summary.update(hostName="B01-CPU2", devices=[2, 3], logs=route.get("logs"),
               stage=target.get("stage"), deviceTestsRun=target.get("deviceTestsRun"),
               cleanupConfirmed=target.get("cleanupConfirmed"), remainingOwnedPids=target.get("remainingOwnedPids"),
               forcedExitPids=target.get("forcedExitPids"), postOccupancy=target.get("postOccupancy"),
               errorClass=target.get("errorClass"), detail=target.get("detail"),
               rankResults=[dict(rank=rank.get("rank"), exitCode=rank.get("exitCode"),
                                 sampleCount=len(rank.get("samples", [])), dataChecksPassed=rank.get("dataChecksPassed"),
                                 contextCleanupConfirmed=rank.get("contextCleanupConfirmed"),
                                 firstErrors=rank.get("firstErrors", [])[:1], cleanupNonzero=rank.get("cleanupNonzero", [])[:3])
                            for rank in target.get("ranks", [])],
               routeEvidence=route.get("ranks", []), savedReport=str(stem.with_suffix(".full.json")))
if remove_rootinfo:
    summary["rootinfoExperiment"] = {key:target.get("rootinfoExperiment", {}).get(key)
                                    for key in ("requested", "path", "backupFile", "originalSha256", "removed", "restored", "restoreError")}
stem.with_suffix(".json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
export = {key:value for key,value in summary.items() if key not in ("routeEvidence", "originalControllerSha256", "postOccupancy")}
export["postDevicesIdle"] = bool(target.get("postOccupancy")) and all(row.get("idle") for row in target["postOccupancy"])
if capture_failure:
    export = {key:export[key] for key in ("sourceCommit", "functionalValidationPassed", "transportExitCode", "hostName",
        "devices", "deviceTestsRun", "cleanupConfirmed", "remainingOwnedPids", "forcedExitPids", "postDevicesIdle", "errorClass", "detail", "savedReport")}
    evidence = []
    for row in route.get("ranks", []):
        item = {"rank": row["rank"], "taskExceptions": [{key: fault[key] for key in
            ("device", "status", "subStatus", "submittedInstruction")} for fault in row["taskExceptions"]]}
        for snapshot in row["failureOperands"]:
            if snapshot.get("mainSource"):
                item["snapshot"] = snapshot
                continue
            item["snapshot"] = {key:snapshot[key] for key in ("beforeClose", "missionPc", "loopStart", "loopEnd",
                "loopPc", "groupsRemaining", "sourceCompleted", "sourceJoined", "metadataCompleted")}
            item["snapshot"]["queryErrors"] = {key:value for key,value in snapshot.items() if key.endswith("Ret") and value}
            transfers = snapshot["transfers"]
            for key in ("instruction", "sourceOffset", "length", "sourceInOwnedPool", "sourceMatchesPublished",
                "tokenQueryRet", "sourceTokenMatchesQuery", "sourceTokenMatchesPlan", "destinationInPeerPool", "destinationTokenMatchesPlan"):
                item["snapshot"][key] = [transfer[key] for transfer in transfers]
        evidence.append(item)
    export["failureEvidence"] = evidence
    export["logs"] = route.get("logs")
    if source_execution == "main":
        export.update(operation="CCU main source dispatch comparison", sourceExecution="main",
            sourceExecutionVerified=source_verified, unmodifiedCandidatePassed=False,
            sourceTransferChunkBytes=chunk_bytes, transferChunkingVerified=chunk_verified,
            diagnosticFunctionalValidationPassed=export.pop("functionalValidationPassed"), rankResults=summary["rankResults"])
encoded = json.dumps(export, ensure_ascii=False)
if len(encoded.encode("utf-8")) > 3000:
    export.pop("logs", None)
    encoded = json.dumps(export, ensure_ascii=False)
assert len(encoded.encode("utf-8")) <= 3000, "compact summary exceeds export budget; inspect saved JSON without replay"
print(encoded, file=sys.stdout if ok else sys.stderr)
sys.exit(0 if ok else 1)
