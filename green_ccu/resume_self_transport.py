"""读取保存的两机构建与当前源码身份；确认完整后才继续尚未启动的 63 功能验证。"""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys


parser = argparse.ArgumentParser(description="不重跑构建；只读确认两机结果，设备验证需显式开启且默认关闭。")
parser.add_argument("--args-file", type=Path, required=True, help="candidate_commit、source_stem、inspection_id；run_device_validation 默认 false，开启时需唯一 run_id。")
params = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
assert {"candidate_commit", "source_stem", "inspection_id"} <= set(params) <= {"candidate_commit", "source_stem", "inspection_id", "run_device_validation", "run_id", "source_node"}
assert params["candidate_commit"] == "aa1db109b05620a7c72af4b9e370ef4748c91ed2"
assert params["source_stem"] == "ccu-self-ctp-aa1db109"
source_node = params.get("source_node")
assert source_node in (None, "B01-CPU1", "B01-CPU2")
assert re.fullmatch(r"ccu-self-ctp-build-inspection-r[1-9]", params["inspection_id"])
validate = params.get("run_device_validation", False)
assert isinstance(validate, bool)
if validate:
    assert re.fullmatch(r"ccu-direct-20261203-self-ctp-r[8-9]", params["run_id"])
state = Path.cwd()
output = state / params["inspection_id"]
assert not output.with_suffix(".json").exists(), "inspection identity already used"
previous = json.loads((state / (params["source_stem"] + ".full.json")).read_text(encoding="utf-8"))
assert previous["candidateCommit"] == params["candidate_commit"]
assert previous["buildsPassed"] is False and "deviceValidation" not in previous
stdout = (state / (params["source_stem"] + ".build.stdout.log")).read_text(encoding="utf-8", errors="replace")
headers = [line[:240] for line in stdout.splitlines() if re.match(r"\[(?:green18 |green63 |summary\])", line)]
remote = "PARAMETERS = " + repr(json.dumps(params)) + "\n" + r'''
import hashlib, json, socket, subprocess
from pathlib import Path
params = json.loads(PARAMETERS)
host = socket.gethostname()
assert host in ('B01-CPU1', 'B01-CPU2')
base = Path('/home/c00996840/ai/TileXR')
source_node = params.get('source_node',host)
source = base / 'build' / params['source_stem'] / source_node / 'source'
connection = __import__('os').environ.get('SSH_CONNECTION','').split()
report = {'operation':'Read saved self transport build result','hostName':host,'serverAddress':connection[2] if len(connection)==4 else None,'deviceTestsRun':False,'success':False,'source':str(source)}
try:
    run = source / 'run/ccu-direct-20261203-build-r1'
    saved = json.loads((run/'result.json').read_text())
    def git(path, *args):
        return subprocess.check_output(['git','-C',str(path),*args],text=True,timeout=10).strip()
    assert saved['hostName']==source_node and saved['commit']==params['candidate_commit'] and saved['success']
    report['savedHostName']=saved['hostName']
    assert saved['selfTransportRegression']['passed']
    checks = saved['selfTransportRegression']['checks']
    assert len(checks)==2 and all(row['expectedOutcomeConfirmed'] and not row['skipped'] and not row['errors'] for row in checks)
    assert git(source,'rev-parse','HEAD')==params['candidate_commit'] and not git(source,'status','--porcelain')
    assert git(base,'rev-parse','HEAD')=='08d90ba578bb06deb1edce280926dce691c6ab81'
    assert git(base,'branch','--show-current')=='codex/ccu-hbm-routing-moonep-20261128' and not git(base,'status','--porcelain')
    artifacts=[]
    for item in saved['artifacts']:
        path=Path(item['path'])
        assert path.resolve().is_relative_to(source.resolve()) and path.is_file()
        assert hashlib.sha256(path.read_bytes()).hexdigest()==item['sha256']
        artifacts.append({'name':path.name,'sha256':item['sha256']})
    assert len(artifacts)==6
    assert next(row['sha256'] for row in artifacts if row['name']=='ccu_routed.o')=='81e5eaa6b2d5636211cb941f4b0acb134b730d65bddace682e7679aef0c92543'
    assert not (source/'run'/params.get('run_id','unused')/host).exists(), 'requested validation directory already exists'
    report.update(success=True,commit=saved['commit'],logs=str(run),sourceUnchanged=True,baselineUnchanged=True,
                  regression=saved['selfTransportRegression'],artifacts=artifacts)
except Exception as exc:
    report.update(errorClass=type(exc).__name__,detail=str(exc)[:200])
print(json.dumps(report))
raise SystemExit(0 if report['success'] else 1)
'''
compile(remote, "read-self-transport-builds.remote.py", "exec")
entry = Path("D:/cross_zone/TileXR-pr252/tools/tssh/tssh.cmd")
system = Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32"
env = dict(os.environ)
env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env.get("PATH", "")
def configured_aliases(value):
    if isinstance(value, dict):
        for key, item in value.items():
            if key == "address" and isinstance(item, str) and item.startswith("tilexr-48a28e04-"):
                yield item
            yield from configured_aliases(item)
    elif isinstance(value, list):
        for item in value:
            yield from configured_aliases(item)
aliases = sorted(set(configured_aliases(json.loads((state / "ccu-direct-clusters.json").read_text(encoding="utf-8")))))
alias_evidence = []
for alias in aliases:
    resolved = subprocess.run([str(system / "OpenSSH/ssh.exe"), "-G", alias], capture_output=True, text=True, timeout=10)
    fields = dict(line.split(" ", 1) for line in resolved.stdout.splitlines() if line.startswith(("hostname ", "user ", "port ")))
    alias_evidence.append({"alias":alias, "resolved":fields, "exitCode":resolved.returncode})
argv = [str(system / "cmd.exe"), "/d", "/c", str(entry), "-C", "ccu-direct-18-63",
        "-c", str(state / "ccu-direct-clusters.json"), "-j", "2", "-I",
        "--connect-timeout", "8", "--timeout", "80", "--ssh", str(system / "OpenSSH/ssh.exe"),
        "--", "python3", "-"]
result = subprocess.run(argv, input=remote.encode(), capture_output=True, env=env, timeout=95)
output.with_suffix(".stdout.log").write_bytes(result.stdout)
output.with_suffix(".stderr.log").write_bytes(result.stderr)
rows = []
for line in result.stdout.decode("utf-8", errors="replace").splitlines():
    at = line.find("{")
    if at < 0:
        continue
    try:
        row = json.loads(line[at:])
    except json.JSONDecodeError:
        continue
    if row.get("operation") == "Read saved self transport build result":
        rows.append(row)
confirmed = (result.returncode == 0 and len(rows) == 2 and all(row.get("success") for row in rows)
             and {row.get("hostName") for row in rows} == {"B01-CPU1", "B01-CPU2"}
             and {row.get("serverAddress") for row in rows} == {row["resolved"].get("hostname") for row in alias_evidence}
             and len(alias_evidence) == 2 and all(row["exitCode"] == 0 for row in alias_evidence))
full = {"operation":"Confirm saved builds and continue pending validation", "previousTransportHeaders":headers,
        "currentAliasResolution":alias_evidence,
        "previousBuildTransportExitCode":previous.get("buildTransportExitCode"),
        "originalBuildWrapperOutcome":previous.get("success"), "buildsConfirmedFromSavedResults":confirmed,
        "transportExitCode":result.returncode,"hosts":rows,"deviceValidationRequested":validate}
output.with_suffix(".json").write_text(json.dumps(full, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
ok = confirmed
smoke = None
if confirmed and validate:
    args_file = state / (params["inspection_id"] + "-smoke-args.json")
    args_file.write_text(json.dumps({"run_id":params["run_id"], "force_peer_endpoints":True,
                                    "candidate_commit":params["candidate_commit"], "source_stem":params["source_stem"],
                                    "source_node":params.get("source_node", "B01-CPU2")}), encoding="utf-8")
    checked = subprocess.run([sys.executable,str(Path(__file__).resolve().parent/"compare_peer_endpoints.py"),
                              "--args-file",str(args_file)],capture_output=True,timeout=325)
    output.with_suffix(".smoke.stdout.log").write_bytes(checked.stdout)
    output.with_suffix(".smoke.stderr.log").write_bytes(checked.stderr)
    saved = state / (params["run_id"] + ".json")
    smoke = json.loads(saved.read_text(encoding="utf-8")) if saved.is_file() else {"detail":"controller stopped before saving summary"}
    ok = checked.returncode == 0 and smoke.get("functionalValidationPassed") is True
    full.update(deviceValidation=smoke,deviceValidationExitCode=checked.returncode)
full["success"] = bool(ok)
output.with_suffix(".full.json").write_text(json.dumps(full, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
summary = {key:value for key,value in full.items() if key not in ("hosts", "deviceValidation")}
summary["hosts"] = [dict({key:row.get(key) for key in ("hostName","serverAddress","savedHostName","success","errorClass","detail")},
                        cpuRegressionPassed=row.get("regression", {}).get("passed")) for row in rows]
summary["deviceValidation"] = {key:smoke.get(key) for key in ("sourceCommit","hostName","devices","functionalValidationPassed","cleanupConfirmed","rankResults","peerEndpointPathVerified","logs","detail")} if smoke else None
summary["savedReport"] = str(output.with_suffix(".full.json"))
print(json.dumps(summary, ensure_ascii=False), file=sys.stdout if ok else sys.stderr)
sys.exit(0 if ok else 1)
