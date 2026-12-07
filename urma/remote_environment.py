"""Read-only environment inventory; never launches an NPU kernel."""
import concurrent.futures
import glob
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess

report = {"probe": "urma-read-environment-v1", "architecture": platform.machine(),
          "npu_test_run": False, "occupancy_checked": False}
exe = shutil.which("npu-smi")
if not exe:
    exe = next((p for p in ("/usr/local/sbin/npu-smi", "/usr/local/Ascend/driver/tools/npu-smi") if Path(p).is_file()), None)
report["npu_smi_present"] = bool(exe)
if exe:
    try:
        proc = subprocess.run([exe, "info"], capture_output=True, text=True, timeout=20)
        lines = []
        for line in proc.stdout.splitlines():
            if re.search(r"process|进程", line, re.I):
                break
            if line.startswith(("+", "|")):
                lines.append(line)
        report["npu"] = {"exit_code": proc.returncode, "device_summary": "\n".join(lines)[:5000]}
    except subprocess.TimeoutExpired:
        report["npu"] = {"status": "TIMEOUT"}
report["urma_devices"] = sorted(glob.glob("/dev/uburma*"))[:32]
report["toolkits"] = []
seen = set()
for value in ("/usr/local/Ascend/ascend-toolkit/latest", "/usr/local/Ascend/cann/latest", "/usr/local/Ascend/latest"):
    root = Path(value).resolve()
    if not root.is_dir() or root in seen:
        continue
    seen.add(root)
    item = {"root": str(root), "versions": [], "headers": []}
    for rel in ("version.cfg", "version.info", "aarch64-linux/ascend_toolkit_install.info", "x86_64-linux/ascend_toolkit_install.info"):
        path = root / rel
        if path.is_file():
            item["versions"].extend(line for line in path.read_text(errors="replace").splitlines() if re.match(r"^\s*[A-Za-z0-9_.-]*version\s*=", line, re.I))
    for rel in ("include/pto/comm/async/urma/urma_types.hpp", "include/ascendc/include/adv_api/hcomm/hcomm.h", "include/hcomm/hcomm_primitives.h"):
        path = root / rel
        if path.is_file():
            data = path.read_text(errors="replace")
            item["headers"].append({"file": rel, "symbols": [s for s in ("ReadNbi", "HcommReadNbi", "UrmaSgeCtx", "sgeNum") if s in data]})
    item["versions"] = item["versions"][:12]
    report["toolkits"].append(item)
report["tools_present"] = {name: bool(shutil.which(name)) for name in ("bisheng", "cmake", "g++", "python3", "urma_admin")}
def occupied(device):
    if not exe:
        return {'device': device, 'state': 'indeterminate', 'reason': 'npu_smi_missing'}
    try:
        p = subprocess.run([exe, 'info', '-t', 'proc-mem', '-i', str(device)],
                           capture_output=True, text=True, timeout=8)
        state = 'indeterminate'
        if p.returncode == 0:
            if re.search(r'Process id\s*:', p.stdout):
                state = 'busy'
            elif re.search(r'NPU ID\s*:\s*' + str(device) + r'(?:\s|$)', p.stdout):
                state = 'idle'
        processes=[]
        for value in re.findall(r'Process id\s*:\s*(\d+)',p.stdout)[:4]:
            pid=int(value)
            item={'pid':pid}
            try:
                command=Path('/proc')/str(pid)/'cmdline'
                argv=command.read_bytes().decode('utf-8','replace').replace('\x00',' ')
                cwd=os.readlink('/proc/'+str(pid)+'/cwd')
                item.update(program=Path(argv.split()[0]).name if argv.split() else '',
                            matches_session_paths='comm-86d5' in argv or 'comm-86d5' in cwd)
                cgroup=(Path('/proc')/str(pid)/'cgroup').read_text()
                ids=re.findall(r'[0-9a-f]{64}',cgroup)
                if ids:
                    found=subprocess.run(['docker','inspect','--format','{{.Name}}',ids[-1]],capture_output=True,text=True,timeout=5)
                    if found.returncode==0: item['container']=found.stdout.strip()
            except (FileNotFoundError,PermissionError,subprocess.TimeoutExpired):
                item['identity']='unavailable'
            processes.append(item)
        return {'device': device, 'state': state, 'probe_exit': p.returncode, 'processes':processes}
    except subprocess.TimeoutExpired:
        return {'device': device, 'state': 'indeterminate', 'reason': 'timeout'}

with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
    report['devices'] = list(pool.map(occupied, range(8)))
report['occupancy_checked'] = True
report['all_eight_idle'] = all(d['state'] == 'idle' for d in report['devices'])
report['python_candidates'] = sorted(set(glob.glob('/root/miniconda3/envs/*/bin/python') +
    glob.glob('/home/miniconda3/envs/*/bin/python') + glob.glob('/opt/conda/envs/*/bin/python') + glob.glob('/root/anaconda3/envs/*/bin/python')))[:12]
report['default_python'] = shutil.which('python3')
if shutil.which('docker'):
    try:
        p = subprocess.run(['docker', 'ps', '--format', '{{.Names}} {{.Image}}'],
                           capture_output=True, text=True, timeout=8)
        report['containers'] = p.stdout.splitlines()[:8] if p.returncode == 0 else []
    except subprocess.TimeoutExpired:
        report['containers'] = []
report['container_toolchains'] = []
for name in ('w30088651-20261207-DeepGEMM', 'w30088651-20261207-DeepGEMM-openeuler'):
    query = """import importlib.metadata as m,json,sys,os,pathlib,glob,subprocess,shutil
v={}
for p in ('torch','torch-npu','numpy','setuptools','ninja'):
 try: v[p]=m.version(p)
 except m.PackageNotFoundError: v[p]=None
roots=[p for p in ('/usr/local/Ascend/cann-9.3.0','/usr/local/Ascend/ascend-toolkit/latest','/usr/local/Ascend/cann/latest') if pathlib.Path(p).is_dir()]
compilers=[]
candidates=sorted(set(glob.glob('/usr/bin/g++*')+glob.glob('/usr/local/bin/g++*')+glob.glob('/opt/*/bin/g++*')+glob.glob('/usr/local/*/bin/g++*')))
for cc in candidates[:12]:
 try:
  version=subprocess.run([cc,'--version'],capture_output=True,text=True,timeout=5)
  check=subprocess.run([cc,'-std=c++20','-fsyntax-only','-x','c++','-'],input='#include <format>\\nint main(){auto x=std::format("{}",1);}',capture_output=True,text=True,timeout=10)
  compilers.append({'path':cc,'version':version.stdout.splitlines()[0] if version.stdout else '', 'std_format_compiles':check.returncode==0})
 except subprocess.TimeoutExpired: compilers.append({'path':cc,'status':'timeout'})
print(json.dumps({'python':sys.executable,'version':sys.version.split()[0],'packages':v,'sdk_roots':roots,'ascend_home':os.environ.get('ASCEND_HOME_PATH'),'compilers':compilers}))
"""
    try:
        p = subprocess.run(['docker', 'exec', name, 'python3', '-c', query],
                           capture_output=True, text=True, timeout=20)
        row = {'container': name, 'exit_code': p.returncode}
        if p.returncode == 0:
            row.update(json.loads(p.stdout))
        report['container_toolchains'].append(row)
    except (subprocess.TimeoutExpired, ValueError):
        report['container_toolchains'].append({'container':name,'status':'unavailable'})
task_root = Path('/tmp/comm-86d5-d9b04ffac8ef')
report['comm_task'] = {'root': str(task_root), 'saved_single_state': None, 'owned_processes': []}
state = task_root / 'single-test-state.json'
if state.is_file():
    report['comm_task']['saved_single_state'] = json.loads(state.read_text())
for log in sorted((task_root / 'functional-single').glob('F*.log')):
    text = log.read_text(errors='replace')
    errors = [line[:350] for line in text.splitlines() if re.search(r'Error:|error:|mismatch|SIGSEGV|SIGABRT', line)][:4]
    report['comm_task'].setdefault('single_logs', []).append({'file':str(log),'error_excerpt':errors})
p = subprocess.run(['ps','-eo','pid,ppid,etime,args'],capture_output=True,text=True,timeout=8)
for line in p.stdout.splitlines()[1:]:
    cols = line.split(None, 3)
    if len(cols) == 4 and str(task_root) in cols[3]:
        report['comm_task']['owned_processes'].append({'pid':int(cols[0]),'ppid':int(cols[1]),'elapsed':cols[2],'program':cols[3].split()[0]})
report['comm_task']['owned_processes'] = report['comm_task']['owned_processes'][:12]
print(json.dumps(report, ensure_ascii=False))
