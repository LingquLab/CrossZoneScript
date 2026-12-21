# Copyright (c) 2026 TileXR Project.
# 只读核对新ModelArts入口作业、SSH配置中的动态端口及本卡状态，保留既有host-key信任检查。
from pathlib import Path
import subprocess,json
from settings import load_request, gateway_command, evidence_dir
args, config = load_request()
gateway = gateway_command(config, initial=True)
evidence = evidence_dir(config)
evidence.mkdir(parents=True, exist_ok=True)
probe=r'''from pathlib import Path
import socket,subprocess,json,os,re
config=Path('/root/.ssh/config');lines=config.read_text().splitlines() if config.exists() else []
print(json.dumps({'hostname':socket.gethostname(),'worker_hosts':os.environ.get('VC_WORKER_HOSTS',''),'job_markers':[k for k,v in os.environ.items() if EXPECTED_JOB in v],'port_variables':{k:v for k,v in os.environ.items() if re.fullmatch(r'(MA|VC)_[A-Z0-9_]*PORT[A-Z0-9_]*',k)},'ssh_host_port_config':[s for s in lines if re.match(r'^\s*(Host|HostName|Port)\s',s,re.I)],'ip':subprocess.check_output(['ip','-br','-4','addr'],text=True),'listeners':subprocess.check_output(['ss','-lnt'],text=True),'npu':subprocess.check_output(['npu-smi','info'],text=True)}))
'''
probe = 'EXPECTED_JOB = ' + repr(config['job_id']) + '\n' + probe
p=subprocess.run(gateway+['python3 -'],input=probe.encode(),capture_output=True,timeout=90)
(evidence/'discover.out').write_bytes(p.stdout);(evidence/'discover.err').write_bytes(p.stderr)
assert p.returncode==0,'gateway discovery failed; inspect saved errors before any retry'
d=json.loads(p.stdout.decode(errors='replace').splitlines()[-1]);assert len(d['worker_hosts'].split(',')) == 8 and all(('ma-job-' + config['job_id'] + '-worker-' + str(i) + '.') in h for i,h in enumerate(d['worker_hosts'].split(','))), 'gateway job identity mismatch'
(evidence/'discovery.json').write_text(json.dumps(d,indent=2));d['npu_health']=[s.strip() for s in d.pop('npu').splitlines() if 'Ascend950' in s or 'running processes' in s];print(json.dumps(d))
