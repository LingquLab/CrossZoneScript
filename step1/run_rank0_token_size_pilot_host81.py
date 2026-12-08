"""Pinned group4_fast build, separate Dispatch A/B, ordered BF16 correctness and Combine timing."""
import json,subprocess,sys
from pathlib import Path
from transport import find_ssh
here=Path(__file__).resolve().parent
import os
assert os.name=='nt'
old=Path('D:/work/UBX\u653b\u5173/2026-12-08-EP16-rank0-fanout-86d7606')
assert old.is_dir(),'Expected old experiment archive directory is missing'
notice=old/'CORRECTION.md'
message='# 实验口径更正\n\n本目录采用固定7168B/token，改变4/8/16KiB分块大小。用户随后明确要求每token占4/8/16KiB，且每个接收rank各收完整token数。因此本目录不符合该需求，不能作为新口径结果。保留全部历史原始数据和已校验ZIP，不做删除或改写。新测试采用每token一包，512token时每个目标分别收2/4/8MiB，并另建目录保存。\n'
if notice.exists():assert notice.read_text(encoding='utf-8')==message
else:
 with notice.open('x',encoding='utf-8') as f:f.write(message)
report={'status':'RUNNING','phase':'build','revision':sys.argv[1]}
try:
 p=subprocess.run([sys.executable,str(here/'build_urma_topology_host81.py'),report['revision']],capture_output=True,text=True,timeout=1650)
 Path('urma-topology-pilot-build.stdout.log').write_text(p.stdout);Path('urma-topology-pilot-build.stderr.log').write_text(p.stderr)
 b=json.loads(p.stdout);assert p.returncode==0 and b['status']=='BUILD_AND_CPU_IMPORT_PASS',b.get('error','Build failed')
 report['wheel_sha256']=b['build']['wheel_sha256']
 cfg=json.loads(Path('direct-selected-host.json').read_text());assert cfg['revision']==report['revision'] and cfg['host']=='90.90.93.81'
 report.update(root=cfg['root'],host=cfg['host'],phase='protocol-and-clock')
 pref=find_ssh(cfg['host'])
 for name in ['health.py','remote_rank0_token_size_pilot.py']:
  p=subprocess.run([*pref,'cat > '+cfg['root']+'/scripts/'+name],input=(here/name).read_text(),capture_output=True,text=True,timeout=35)
  assert p.returncode==0,'Harness upload failed: '+name
 p=subprocess.run([*pref,'python3 '+cfg['root']+'/scripts/remote_rank0_token_size_pilot.py '+cfg['root']+'/config.json'],capture_output=True,text=True,timeout=3100)
 Path('urma-topology-pilot-gate.stdout.log').write_text(p.stdout);Path('urma-topology-pilot-gate.stderr.log').write_text(p.stderr)
 assert p.returncode==0,'Remote gate command failed; inspect saved evidence without replay'
 d=json.loads(p.stdout);report.update(d);assert d['status']=='PASS',d.get('error','Gate failed')
except Exception as e:
 if report.get('status') not in ('WAITING_FOR_IDLE','RUNNING_AFTER_TIMEOUT'):report['status']='FAIL'
 report['error']=str(e)[-300:]
Path('urma-topology-pilot-result.json').write_text(json.dumps(report,indent=2))
out=json.dumps(report,ensure_ascii=True,separators=(',',':'));assert len(out.encode())<3100;print(out)
sys.exit(0 if report['status']=='PASS' else 1)
