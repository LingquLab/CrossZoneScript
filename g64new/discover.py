# Copyright (c) 2026 TileXR Project.
# 只读核对新ModelArts入口作业、SSH配置中的动态端口及本卡状态，保留既有host-key信任检查。
from pathlib import Path
import subprocess,json
root=Path.cwd();evidence=root/'g64new-evidence';evidence.mkdir(exist_ok=True)
gateway=['ssh','-i',str(Path.home()/'Downloads/public_huabei3_fp8.pem'),'-o','BatchMode=yes','-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=15','-p','30234','root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com']
probe=r'''from pathlib import Path
import socket,subprocess,json,os,re
config=Path('/root/.ssh/config');lines=config.read_text().splitlines() if config.exists() else []
print(json.dumps({'hostname':socket.gethostname(),'worker_hosts':os.environ.get('VC_WORKER_HOSTS',''),'job_markers':[k for k,v in os.environ.items() if '2ff29a5e-7b10-46f8-9268-ea46e153cbfd' in v],'port_variables':{k:v for k,v in os.environ.items() if re.fullmatch(r'(MA|VC)_[A-Z0-9_]*PORT[A-Z0-9_]*',k)},'ssh_host_port_config':[s for s in lines if re.match(r'^\s*(Host|HostName|Port)\s',s,re.I)],'ip':subprocess.check_output(['ip','-br','-4','addr'],text=True),'listeners':subprocess.check_output(['ss','-lnt'],text=True),'npu':subprocess.check_output(['npu-smi','info'],text=True)}))
'''
p=subprocess.run(gateway+['python3 -'],input=probe.encode(),capture_output=True,timeout=90)
(evidence/'discover.out').write_bytes(p.stdout);(evidence/'discover.err').write_bytes(p.stderr)
assert p.returncode==0,'gateway discovery failed; inspect saved errors before any retry'
d=json.loads(p.stdout.decode(errors='replace').splitlines()[-1]);(evidence/'discovery.json').write_text(json.dumps(d,indent=2));d['npu_health']=[s.strip() for s in d.pop('npu').splitlines() if 'Ascend950' in s or 'running processes' in s];print(json.dumps(d))
