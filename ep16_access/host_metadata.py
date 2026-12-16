"""Host/container visibility only; imports no accelerator framework."""
import base64
import json
import shlex
import subprocess

container = '''import json,re,shutil,subprocess
from pathlib import Path
binary=shutil.which('npu-smi')
if not binary:
 candidate=Path('/usr/local/Ascend/driver/tools/npu-smi')
 if candidate.is_file():binary=str(candidate)
row=dict(device_nodes=[i for i in range(8) if Path('/dev/davinci'+str(i)).exists()],npu_smi_found=bool(binary))
if binary:
 try:
  result=subprocess.run([binary,'info'],capture_output=True,text=True,timeout=8)
  row['npu_query_exit']=result.returncode
  row['devices']=[dict(device=int(i),model=model,health=health) for i,model,health in re.findall(r'^\\|\\s*(\\d+)\\s*\\|\\s*(Ascend\\w+)\\s*\\|\\s*(\\w+)\\s*\\|',result.stdout,re.M)]
 except subprocess.TimeoutExpired:row['npu_query_error']='timeout'
print(json.dumps(row))
'''
row = dict(ssh_accessible=True)
try:
    state = subprocess.run(["docker", "inspect", "--format", "{{.State.Running}}", "deepep_test"],
                           capture_output=True, text=True, timeout=6)
    row["container_running"] = state.returncode == 0 and state.stdout.strip() == "true"
    if row["container_running"]:
        code = "import base64;exec(base64.b64decode(" + repr(base64.b64encode(container.encode()).decode()) + "))"
        result = subprocess.run(["docker", "exec", "deepep_test", "/usr/local/python3.12.13/bin/python3", "-c", code],
                                capture_output=True, text=True, timeout=12)
        row["container_probe_exit"] = result.returncode
        if result.returncode == 0:
            row["container"] = json.loads(result.stdout)
except FileNotFoundError:
    row["container_probe_error"] = "required_program_missing"
except subprocess.TimeoutExpired:
    row["container_probe_error"] = "timeout"
print(json.dumps(row))
