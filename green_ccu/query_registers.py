"""经会话已有 tssh 清单执行有界寄存器查询，原始诊断日志保留在绿区。"""

import argparse
import base64
import json
import os
from pathlib import Path
import subprocess
import sys


parser = argparse.ArgumentParser(description="只查询指定卡的本轮 CCU mission；不提交 payload 或复位。")
parser.add_argument("--args-file", type=Path, required=True, help="Bridge 提供的显式查询参数 JSON，无默认设备。")
params = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
expected = {"target_host_name", "source_template", "source_commit", "run_id", "devices", "mission_id", "cke_start"}
assert set(params) == expected
here = Path(__file__).resolve().parent
remote = "PARAMETERS = " + repr(json.dumps(params)) + "\n"
remote += "CPP_SOURCE = " + repr(base64.b64encode((here / "query_registers.cpp").read_bytes()).decode()) + "\n"
remote += (here / "query_registers_remote.py").read_text(encoding="utf-8")
state = Path.cwd()
entry = Path("D:/cross_zone/TileXR-pr252/tools/tssh/tssh.cmd")
system = Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32"
env = dict(os.environ)
env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env.get("PATH", "")
argv = [str(system / "cmd.exe"), "/d", "/c", str(entry), "-C", "ccu-direct-18-63",
        "-c", str(state / "ccu-direct-clusters.json"), "-j", "2", "-I",
        "--connect-timeout", "8", "--timeout", "220", "--ssh", str(system / "OpenSSH/ssh.exe"),
        "--", "python3", "-"]
result = subprocess.run(argv, input=remote.encode(), capture_output=True, env=env, timeout=235)
stem = state / params["run_id"]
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
    if row.get("operation") in ("CCU query skipped", "Query existing CCU mission and handshake registers"):
        rows.append(row)
ok = result.returncode == 0 and len(rows) == 2 and any(row.get("hostName") == params["target_host_name"] and row.get("success") for row in rows)
report = {"operation": "Bounded CCU register query", "success": ok,
          "transportExitCode": result.returncode, "hosts": rows, "deviceWorkloadsStarted": False}
stem.with_suffix(".json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(json.dumps(report, ensure_ascii=False), file=sys.stdout if ok else sys.stderr)
sys.exit(0 if ok else 1)
