"""Pinned group4_fast build, separate Dispatch A/B, ordered BF16 correctness and Combine timing."""
import json,subprocess,sys
from pathlib import Path
from transport import find_ssh
here=Path(__file__).resolve().parent
report={'status':'RUNNING','phase':'build','revision':sys.argv[1]}
try:
 p=subprocess.run([sys.executable,str(here/'build_group4_short_queue_host81.py'),report['revision']],capture_output=True,text=True,timeout=1650)
 Path('group4-short-queue-build.stdout.log').write_text(p.stdout);Path('group4-short-queue-build.stderr.log').write_text(p.stderr)
 b=json.loads(p.stdout);assert p.returncode==0 and b['status']=='BUILD_AND_CPU_IMPORT_PASS',b.get('error','Build failed')
 report['wheel_sha256']=b['build']['wheel_sha256']
 cfg=json.loads(Path('direct-selected-host.json').read_text());assert cfg['revision']==report['revision'] and cfg['host']=='90.90.93.81'
 report.update(root=cfg['root'],host=cfg['host'],phase='protocol-and-clock')
 pref=find_ssh(cfg['host'])
 for name in ['health.py','reference.py','npu_group4_ab_verify.py','npu_group4_short_queue_verify.py','npu_group4_short_queue_bench.py','remote_group4_short_queue_gate.py']:
  p=subprocess.run([*pref,'cat > '+cfg['root']+'/scripts/'+name],input=(here/name).read_text(),capture_output=True,text=True,timeout=35)
  assert p.returncode==0,'Harness upload failed: '+name
 p=subprocess.run([*pref,'python3 '+cfg['root']+'/scripts/remote_group4_short_queue_gate.py '+cfg['root']+'/config.json'],capture_output=True,text=True,timeout=7300)
 Path('group4-short-queue-gate.stdout.log').write_text(p.stdout);Path('group4-short-queue-gate.stderr.log').write_text(p.stderr)
 assert p.returncode==0,'Remote gate command failed; inspect saved evidence without replay'
 d=json.loads(p.stdout);report.update(d);assert d['status']=='PASS',d.get('error','Gate failed')
except Exception as e:
 if report.get('status') not in ('WAITING_FOR_IDLE','RUNNING_AFTER_TIMEOUT'):report['status']='FAIL'
 report['error']=str(e)[-300:]
Path('group4-short-queue-result.json').write_text(json.dumps(report,indent=2))
out=json.dumps(report,ensure_ascii=True,separators=(',',':'));assert len(out.encode())<3100;print(out)
sys.exit(0 if report['status']=='PASS' else 1)
