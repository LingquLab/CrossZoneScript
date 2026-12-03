"""复用本会话的有界查询控制器，查询保存现场所选 PFE 的 self RTP/CTP。"""

import argparse
import base64
import json
import os
from pathlib import Path
import re
import subprocess
import sys


parser = argparse.ArgumentParser(description="查询 63 的 2/3 卡 self TP；不创建 CQ/QP 或提交设备任务。")
parser.add_argument("--args-file", type=Path, required=True, help="显式给出 host、source、commit、run_id、devices、eid_indices、pfe_id；无默认设备。")
params = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
required = {"target_host_name", "source_template", "source_commit", "run_id", "devices", "eid_indices", "pfe_id"}
assert required <= set(params) <= required | {"inspect_compile_failure_run_id"}
assert params["target_host_name"] == "B01-CPU2" and params["devices"] == [2, 3]
assert params["eid_indices"] == {"2": 3, "3": 0} and params["pfe_id"] == 3
here = Path(__file__).resolve().parent
controller = (here / "query_registers_remote.py").read_text(encoding="utf-8")
replacements = {
    'assert devices == [2, 3] and params["mission_id"] == 6': 'assert devices == [2, 3] and params["pfe_id"] == 3',
    'assert isinstance(params["cke_start"], int) and 1 <= params["cke_start"] <= 65526': 'assert params["eid_indices"] == {"2": 3, "3": 0}',
    'str(params["mission_id"]), str(params["cke_start"])': 'str(params["eid_indices"][str(dev)]), str(params["pfe_id"])',
    'Query existing CCU mission and handshake registers': 'Query self RTP and CTP availability',
    'query_registers.cpp': 'query_self_tp.cpp',
    'CCU_REGISTER_QUERY ': 'CCU_SELF_TP_QUERY ',
}
for old, new in replacements.items():
    assert controller.count(old) == 1, "query controller changed; inspect before adapting"
    controller = controller.replace(old, new)
start = controller.index('    # ', controller.index('env["ASCEND_PROCESS_LOG_PATH"]'))
end = controller.index('    cpp = run /', start)
controller = controller[:start] + controller[end:]
remote = ""
if "inspect_compile_failure_run_id" in params:
    previous = params["inspect_compile_failure_run_id"]
    assert re.fullmatch(r"ccu-read-self-tp-20261203-r[1-9]", previous)
    remote += "import json, socket\nfrom pathlib import Path\nif socket.gethostname() == 'B01-CPU2':\n"
    remote += "    _build_log = Path('/home/c00996840/ai/TileXR/run') / " + repr(previous) + " / 'B01-CPU2/build.log'\n"
    remote += "    assert _build_log.stat().st_size <= 32768\n    _errors = [line.strip() for line in _build_log.read_text(errors='replace').splitlines() if 'error:' in line]\n"
    remote += "    assert _errors and all('TILEXR_CCU_HCCP_ASYNC_EAGAIN' in line and 'not declared' in line for line in _errors), 'saved compilation failure needs separate inspection'\n"
    remote += "    print(json.dumps({'operation':'Inspect previous self TP compilation failure','hostName':'B01-CPU2','errorClass':'private constant not declared','errorCount':len(_errors),'deviceWorkloadsStarted':False}))\n"
remote += "PARAMETERS = " + repr(json.dumps(params)) + "\n"
remote += "CPP_SOURCE = " + repr(base64.b64encode((here / "query_self_tp.cpp").read_bytes()).decode()) + "\n"
remote += controller
compile(remote, "query-self-tp.remote.py", "exec")
state = Path.cwd()
stem = state / params["run_id"]
assert not stem.with_suffix(".remote.py").exists(), "run identity used; do not replay"
stem.with_suffix(".remote.py").write_text(remote, encoding="utf-8")
entry = Path("D:/cross_zone/TileXR-pr252/tools/tssh/tssh.cmd")
system = Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32"
env = dict(os.environ)
env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env.get("PATH", "")
argv = [str(system / "cmd.exe"), "/d", "/c", str(entry), "-C", "ccu-direct-18-63",
        "-c", str(state / "ccu-direct-clusters.json"), "-j", "2", "-I",
        "--connect-timeout", "8", "--timeout", "180", "--ssh", str(system / "OpenSSH/ssh.exe"),
        "--", "python3", "-"]
result = subprocess.run(argv, input=remote.encode(), capture_output=True, env=env, timeout=195)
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
    if row.get("operation") in ("CCU query skipped", "Query self RTP and CTP availability", "Inspect previous self TP compilation failure"):
        rows.append(row)
hosts = [row for row in rows if row.get("operation") != "Inspect previous self TP compilation failure"]
ok = result.returncode == 0 and len(hosts) == 2 and any(row.get("hostName") == "B01-CPU2" and row.get("success") for row in hosts)
report = {"operation":"Bounded self TP availability query", "success":ok,
          "transportExitCode":result.returncode, "hosts":rows, "deviceWorkloadsStarted":False}
stem.with_suffix(".json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(json.dumps(report, ensure_ascii=False), file=sys.stdout if ok else sys.stderr)
sys.exit(0 if ok else 1)
