"""复用已保存的双卡控制器，仅显式切换 peer 端点路径并保存独立结果。"""

import argparse
import ast
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys


def prepare_controller(original, run_id):
    """保留原控制器的设备、用例和清理，只改变路由开关与结果目录。"""
    tree = ast.parse(original)
    gates = [node for node in tree.body if isinstance(node, ast.If)
             and isinstance(node.test, ast.Compare)
             and isinstance(node.test.left, ast.Name) and node.test.left.id == "host"
             and len(node.test.ops) == 1 and isinstance(node.test.ops[0], ast.NotEq)
             and isinstance(node.test.comparators[0], ast.Constant)
             and node.test.comparators[0].value == "B01-CPU2"]
    assert len(gates) == 1, "saved controller must gate the workload to B01-CPU2"
    assert any(isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
               and isinstance(node.func.value, ast.Name) and node.func.value.id == "sys"
               and node.func.attr == "exit" for node in ast.walk(gates[0]))
    device_assignments = [node for node in tree.body if isinstance(node, ast.Assign)
                          and any(isinstance(target, ast.Name) and target.id == "devices"
                                  for target in node.targets)]
    assert len(device_assignments) == 1 and ast.literal_eval(device_assignments[0].value) == [2, 3]
    assert "ccu-route-log-5ff74887" in original
    assert "preOccupancy" in original and "postOccupancy" in original
    assert "cleanupConfirmed" in original
    assert original.count("env.update(") == 1
    assert "TILEXR_CCU_DIRECT_FORCE_PEER_ENDPOINTS" not in original
    old_id = "ccu-direct-20261203-diagnostic-r4"
    assert original.count(old_id) == 1
    updated = original.replace(old_id, run_id).replace(
        "env.update(", "env.update(TILEXR_CCU_DIRECT_FORCE_PEER_ENDPOINTS='1',", 1)
    compile(updated, "peer-endpoints.remote.py", "exec")
    return updated


parser = argparse.ArgumentParser(description="固定 63 的 2/3 卡，只显式启用既有 peer 端点路径；默认不执行测试。")
parser.add_argument("--args-file", type=Path, required=True, help="Bridge 参数：唯一 run_id 与 force_peer_endpoints=true；无默认开启值。")
params = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
assert set(params) == {"run_id", "force_peer_endpoints"}
assert params["force_peer_endpoints"] is True, "experiment requires the explicit route switch"
run_id = params["run_id"]
assert re.fullmatch(r"ccu-direct-20261203-peer-endpoints-r[5-9]", run_id)
state = Path.cwd()
stem = state / run_id
assert not stem.with_suffix(".remote.py").exists(), "run identity already used; do not replay"
original = (state / "green63-ccu-wait-status-r4.remote.py").read_text(encoding="utf-8")
updated = prepare_controller(original, run_id)
stem.with_suffix(".remote.py").write_text(updated, encoding="utf-8")

# 原控制器仍按原约定输出全部证据。这里只在退出后读取本轮日志，补充实际路径字段。
collector = r'''
import json, re, socket
from pathlib import Path
if socket.gethostname() == 'B01-CPU2':
    source = Path('/home/c00996840/ai/TileXR/build/ccu-route-log-5ff74887/B01-CPU2/source')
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
                      'peerEndpointImports':sum('peerEndpoint imported' in line for line in lines),
                      'legacyChannelExports':sum('endpointRoute channelRoute' in line for line in lines),
                      'resourceChannelInstalls':sum('resourceChannel' in line and 'ret=0' in line for line in lines),
                      'waitErrorStatuses':[{key:int(value) for key,value in re.findall(r'\b(rank|epoch|ret|deviceStatus|executionError)=(-?[0-9]+)', line)} for line in lines if line.startswith('routed_wait_error ')][:2],
                      'cleanupMarkers':[line[:180] for line in lines if line.startswith(('routed_context_cleanup ', 'routed_exit '))][:3]})
    print(json.dumps({'operation':'Read forced peer endpoint experiment route','hostName':'B01-CPU2','ranks':ranks,'logs':str(run)}))
'''
remote = "RUN_ID = " + repr(run_id) + "\n"
remote += "import socket, subprocess\nif socket.gethostname() == 'B01-CPU2':\n    assert subprocess.check_output(['git', '-C', '/home/c00996840/ai/TileXR/build/ccu-route-log-5ff74887/B01-CPU2/source', 'rev-parse', 'HEAD'], text=True, timeout=10).strip() == '5ff74887831c74753f172a65dbacfcb5f0acd33a'\n"
remote += "_saved_controller = " + repr(updated) + "\n"
remote += "_controller_code = 0\ntry:\n    exec(compile(_saved_controller, 'peer-endpoints.remote.py', 'exec'))\nexcept SystemExit as _exit:\n    _controller_code = _exit.code or 0\n"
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
ok = (result.returncode == 0 and target.get("success") is True
      and target.get("cleanupConfirmed") is True and route_verified)
full = {"operation":"One-variable peer endpoint path validation", "sourceCommit":"5ff74887831c74753f172a65dbacfcb5f0acd33a",
        "originalControllerSha256":hashlib.sha256(original.encode()).hexdigest(),
        "forcePeerEndpoints":True, "peerEndpointPathVerified":route_verified, "functionalValidationPassed":ok,
        "transportExitCode":result.returncode, "hosts":rows}
stem.with_suffix(".full.json").write_text(json.dumps(full, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
summary = {key:value for key,value in full.items() if key != "hosts"}
summary.update(hostName="B01-CPU2", devices=[2, 3], logs=route.get("logs"),
               stage=target.get("stage"), deviceTestsRun=target.get("deviceTestsRun"),
               cleanupConfirmed=target.get("cleanupConfirmed"), remainingOwnedPids=target.get("remainingOwnedPids"),
               forcedExitPids=target.get("forcedExitPids"), postOccupancy=target.get("postOccupancy"),
               errorClass=target.get("errorClass"), detail=target.get("detail"),
               rankResults=[{key:rank.get(key) for key in ("rank", "exitCode", "sampleCount", "dataChecksPassed", "contextCleanupConfirmed", "firstErrors", "cleanupNonzero")} for rank in target.get("ranks", [])],
               routeEvidence=route.get("ranks", []), savedReport=str(stem.with_suffix(".full.json")))
stem.with_suffix(".json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(json.dumps(summary, ensure_ascii=False), file=sys.stdout if ok else sys.stderr)
sys.exit(0 if ok else 1)
