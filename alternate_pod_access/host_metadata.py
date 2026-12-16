"""Host/container visibility only; imports no accelerator framework."""
import base64
import json
import shlex
import shutil
import re
from pathlib import Path
import platform
import subprocess

container = '''import json,re,shutil,subprocess,sys,platform
from importlib.metadata import version,PackageNotFoundError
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
row['python']=sys.version.split()[0]
row['arch']=platform.machine()
row['packages']={}
for name in ['torch','torch_npu','tilexr']:
 try:row['packages'][name]=version(name)
 except PackageNotFoundError:row['packages'][name]=None
print(json.dumps(row))
''' 
row = dict(ssh_accessible=True,arch=platform.machine())
binary=shutil.which('npu-smi') or '/usr/local/sbin/npu-smi'
try:
    result=subprocess.run([binary,'info'],capture_output=True,text=True,timeout=8)
    row['host_npu_query_exit']=result.returncode
    row['host_devices']=[dict(device=int(i),model=model,health=health) for i,model,health in re.findall(r'^\|\s*(\d+)\s*\|\s*(Ascend\w+)\s*\|\s*(\w+)\s*\|',result.stdout,re.M)]
except FileNotFoundError:row['host_npu_error']='tool_missing'
except subprocess.TimeoutExpired:row['host_npu_error']='timeout'

try:
    names=subprocess.run(['docker','ps','--format','{{.Names}}'],capture_output=True,text=True,timeout=5)
    row['running_containers']=names.stdout.splitlines()[:12] if names.returncode==0 else []
    state = subprocess.run(["docker", "inspect", "--format", "{{.State.Running}}", "deepep_test"],
                           capture_output=True, text=True, timeout=6)
    row["container_running"] = state.returncode == 0 and state.stdout.strip() == "true"
    if row["container_running"]:
        code = "import base64;exec(base64.b64decode(" + repr(base64.b64encode(container.encode()).decode()) + "))"
        shell='if [ -x /usr/local/python3.12.13/bin/python3 ]; then exec /usr/local/python3.12.13/bin/python3 -c '+shlex.quote(code)+'; else exec python3 -c '+shlex.quote(code)+'; fi'
        result = subprocess.run(["docker", "exec", "deepep_test", "sh", "-c", shell],
                                capture_output=True, text=True, timeout=12)
        row["container_probe_exit"] = result.returncode
        if result.returncode == 0:
            row["container"] = json.loads(result.stdout)
except FileNotFoundError:
    row["container_probe_error"] = "required_program_missing"
except subprocess.TimeoutExpired:
    row["container_probe_error"] = "timeout"
print(json.dumps(row))
