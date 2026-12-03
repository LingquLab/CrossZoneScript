"""部署固定提交并复用已核对的双机构建流程，通过 CPU 回归后按显式开关验证 63。"""

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys


parser = argparse.ArgumentParser(description="两机隔离构建 self TP 修复并验证 CPU 回归；设备验证默认关闭。")
parser.add_argument("--args-file", type=Path, required=True, help="显式 candidate_commit、source_stem；run_device_validation 默认 false，开启时还需 run_id。")
params = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
assert {"candidate_commit", "source_stem"} <= set(params) <= {"candidate_commit", "source_stem", "run_device_validation", "run_id"}
commit, stem = params["candidate_commit"], params["source_stem"]
assert re.fullmatch(r"[0-9a-f]{40}", commit) and re.fullmatch(r"ccu-self-ctp-[0-9a-f]{8}", stem)
validate = params.get("run_device_validation", False)
assert isinstance(validate, bool)
if validate:
    assert re.fullmatch(r"ccu-direct-20261203-self-ctp-r[7-9]", params["run_id"])
state = Path.cwd()
output = state / stem
assert not output.with_suffix(".build.remote.py").exists(), "build identity already used; inspect prior effects"
repository = Path("D:/cross_zone/TileXR-pr252")
branch = "codex/ccu-route-bind-stable-20261203"


def git(*args):
    result = subprocess.run(["git", "-C", str(repository), *args], capture_output=True, timeout=120)
    assert result.returncode == 0, "Windows Git step failed; raw diagnostics withheld"
    return result.stdout.decode("utf-8").strip()


before = (git("rev-parse", "HEAD"), git("branch", "--show-current"), git("status", "--porcelain"))
assert before == ("08d90ba578bb06deb1edce280926dce691c6ab81", "codex/ccu-hbm-routing-moonep-20261128", "")
git("fetch", "--no-tags", "origin", "refs/heads/" + branch + ":refs/remotes/origin/" + branch)
assert git("rev-parse", "refs/remotes/origin/" + branch) == commit
package = output.with_suffix(".bundle")
assert not package.exists(), "bundle identity already used"
git("bundle", "create", str(package), "refs/remotes/origin/" + branch, "^08d90ba578bb06deb1edce280926dce691c6ab81")
bundle = package.read_bytes()
bundle_hash = hashlib.sha256(bundle).hexdigest()
controller = (state / "ccu-route-log-build-r1.remote.py").read_text(encoding="utf-8")
assert hashlib.sha256(controller.encode()).hexdigest() == "27888f5cf30921a976dc4cd7b4ae659442581a1f97adced14a09ab9da632aba9"
replacements = {
    "5ff74887831c74753f172a65dbacfcb5f0acd33a": (commit, 1),
    "ccu-route-log-5ff74887": (stem, 2),
    "ccu-route-log-deploy-5ff74887": (stem + "-deploy", 1),
    "8f974d8b9fb7dd9b1c75ba5bc7af6b8ae4979c802d01fbd9e00fa129cb1482ea": (bundle_hash, 2),
}
for old, (new, count) in replacements.items():
    assert controller.count(old) == count, "build controller changed; inspect before adapting"
    controller = controller.replace(old, new)
regression = (Path(__file__).resolve().parent / "self_transport_regression.py").read_bytes()
anchor = "    command('configure',"
assert controller.count(anchor) == 1
regression_step = "    command('self-transport-regression',['python3',str(inbox/'self_transport_regression.py'),'--source',str(root),'--run-dir',str(run/'self-transport-regression')],120)\n"
regression_step += "    report['selfTransportRegression']=json.loads((run/'self-transport-regression/result.json').read_text())\n    assert report['selfTransportRegression']['passed'], 'CPU transport regression failed'\n"
controller = controller.replace(anchor, regression_step + anchor)
prefix = "import base64, hashlib, socket\nfrom pathlib import Path\n"
prefix += "_inbox = Path('/home/c00996840/ai/TileXR/run') / " + repr(stem + "-deploy") + " / socket.gethostname()\n"
prefix += "assert socket.gethostname() in ('B01-CPU1','B01-CPU2')\n_inbox.mkdir(parents=True, exist_ok=False)\n"
prefix += "_bundle = base64.b64decode(" + repr(base64.b64encode(bundle).decode()) + ")\n"
prefix += "assert hashlib.sha256(_bundle).hexdigest() == " + repr(bundle_hash) + "\n(_inbox/'candidate.bundle').write_bytes(_bundle)\n"
prefix += "(_inbox/'self_transport_regression.py').write_bytes(base64.b64decode(" + repr(base64.b64encode(regression).decode()) + "))\n"
remote = prefix + controller
compile(remote, "self-transport-build.remote.py", "exec")
output.with_suffix(".build.remote.py").write_text(remote, encoding="utf-8")
entry = repository / "tools/tssh/tssh.cmd"
system = Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32"
env = dict(os.environ)
env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env.get("PATH", "")
argv = [str(system / "cmd.exe"), "/d", "/c", str(entry), "-C", "ccu-direct-18-63",
        "-c", str(state / "ccu-direct-clusters.json"), "-j", "2", "-I",
        "--connect-timeout", "8", "--timeout", "600", "--ssh", str(system / "OpenSSH/ssh.exe"),
        "--", "python3", "-"]
result = subprocess.run(argv, input=remote.encode(), capture_output=True, env=env, timeout=625)
output.with_suffix(".build.stdout.log").write_bytes(result.stdout)
output.with_suffix(".build.stderr.log").write_bytes(result.stderr)
rows = []
for line in result.stdout.decode("utf-8", errors="replace").splitlines():
    at = line.find("{")
    if at < 0:
        continue
    try:
        row = json.loads(line[at:])
    except json.JSONDecodeError:
        continue
    if row.get("operation") == "Build PR252 CCU SDK and routed direct case":
        rows.append(row)
after = (git("rev-parse", "HEAD"), git("branch", "--show-current"), git("status", "--porcelain"))
build_ok = (result.returncode == 0 and len(rows) == 2 and after == before
            and {row.get("hostName") for row in rows} == {"B01-CPU1", "B01-CPU2"}
            and all(row.get("success") and row.get("commit") == commit
                    and row.get("selfTransportRegression", {}).get("passed") for row in rows))
full = {"operation":"Build and validate self transport candidate", "candidateCommit":commit,
        "bundleSha256":bundle_hash, "buildsPassed":build_ok, "windowsBaselineUnchanged":after == before,
        "buildTransportExitCode":result.returncode, "buildHosts":rows, "deviceValidationRequested":validate}
output.with_suffix(".build.json").write_text(json.dumps(full, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
ok = build_ok
smoke = None
if build_ok and validate:
    smoke_args = state / (stem + "-smoke-args.json")
    smoke_args.write_text(json.dumps({"run_id":params["run_id"], "force_peer_endpoints":True,
                                     "candidate_commit":commit, "source_stem":stem}), encoding="utf-8")
    checked = subprocess.run([sys.executable, str(Path(__file__).resolve().parent / "compare_peer_endpoints.py"),
                              "--args-file", str(smoke_args)], capture_output=True, timeout=325)
    output.with_suffix(".smoke.stdout.log").write_bytes(checked.stdout)
    output.with_suffix(".smoke.stderr.log").write_bytes(checked.stderr)
    saved = state / (params["run_id"] + ".json")
    smoke = json.loads(saved.read_text(encoding="utf-8")) if saved.is_file() else {"detail":"smoke controller stopped before saving its summary"}
    ok = checked.returncode == 0 and smoke.get("functionalValidationPassed") is True
    full.update(deviceValidationExitCode=checked.returncode, deviceValidation=smoke)
full["success"] = bool(ok)
output.with_suffix(".full.json").write_text(json.dumps(full, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
summary = {"operation":full["operation"], "candidateCommit":commit, "buildsPassed":build_ok,
           "windowsBaselineUnchanged":after == before, "functionalValidationPassed":smoke.get("functionalValidationPassed") if smoke else None,
           "buildHosts":[{key:row.get(key) for key in ("hostName", "success", "stage", "errorClass", "detail", "firstErrors", "selfTransportRegression", "logs")} for row in rows],
           "deviceValidation":{key:smoke.get(key) for key in ("hostName", "devices", "stage", "detail", "cleanupConfirmed", "remainingOwnedPids", "forcedExitPids", "rankResults", "peerEndpointPathVerified", "logs")} if smoke else None,
           "savedReport":str(output.with_suffix(".full.json")), "success":bool(ok)}
print(json.dumps(summary, ensure_ascii=False), file=sys.stdout if ok else sys.stderr)
sys.exit(0 if ok else 1)
