"""Fresh pinned CPU build, then one-seed BS32 startup credit/order gate; preserve each phase."""
import json,subprocess,sys
from pathlib import Path
from transport import find_ssh
here=Path(__file__).resolve().parent
report={'status':'RUNNING','phase':'build','revision':'9c3221532367ecf092bdb29f1c35b19fbafeba1f'}
try:
 p=subprocess.run([sys.executable,str(here/'build_bs32_early_credit_host81.py')],capture_output=True,text=True,timeout=1650)
 Path('bs32-early-credit-build.stdout.log').write_text(p.stdout);Path('bs32-early-credit-build.stderr.log').write_text(p.stderr)
 b=json.loads(p.stdout);assert p.returncode==0 and b['status']=='BUILD_AND_CPU_IMPORT_PASS',b.get('error','Build failed')
 report['wheel_sha256']=b['build']['wheel_sha256']
 cfg=json.loads(Path('direct-selected-host.json').read_text());assert cfg['revision']==report['revision'] and cfg['host']=='90.90.93.81'
 report.update(root=cfg['root'],host=cfg['host'],phase='protocol-and-clock')
 pref=find_ssh(cfg['host'])
 for name in ['health.py','clear_devices_for_test.py','reference.py','npu_bs32_wire_verify.py','npu_bs32_early_credit_bench.py','remote_bs32_early_credit_gate.py']:
  p=subprocess.run([*pref,'cat > '+cfg['root']+'/scripts/'+name],input=(here/name).read_text(),capture_output=True,text=True,timeout=35)
  assert p.returncode==0,'Harness upload failed: '+name
 p=subprocess.run([*pref,'python3 '+cfg['root']+'/scripts/remote_bs32_early_credit_gate.py '+cfg['root']+'/config.json'],capture_output=True,text=True,timeout=1900)
 Path('bs32-early-credit-gate.stdout.log').write_text(p.stdout);Path('bs32-early-credit-gate.stderr.log').write_text(p.stderr)
 assert p.returncode==0,'Remote gate command failed; inspect saved evidence without replay'
 d=json.loads(p.stdout);report.update(d);assert d['status']=='PASS',d.get('error','Gate failed')
except Exception as e:report.update(status='FAIL',error=str(e)[-300:])
Path('bs32-early-credit-result.json').write_text(json.dumps(report,indent=2))
out=json.dumps(report,ensure_ascii=True,separators=(',',':'));assert len(out.encode())<3100;print(out)
sys.exit(0 if report['status']=='PASS' else 1)
