
import re
m=subprocess.run(['npu-smi','info','-m'],capture_output=True,text=True,timeout=20)
(PREFLIGHT/'mapping.txt').write_text(m.stdout+m.stderr)
ids=[int(x.split()[0]) for x in m.stdout.splitlines() if len(x.split())>=5 and all(y.isdigit() for y in x.split()[:4])]
assert m.returncode==0 and sorted(ids)==list(range(16)), 'Mapped16 devices not proven'
for device in range(16):
 h=subprocess.run(['npu-smi','info','-t','health','-i',str(device)],capture_output=True,text=True,timeout=10)
 (PREFLIGHT/('health-'+str(device)+'.txt')).write_text(h.stdout+h.stderr)
 assert h.returncode==0 and re.search(r'Health Status\s*:\s*OK',h.stdout), 'Device health gate failed'
prior=pathlib.Path('/root/deepep-build-validation/compact-sender-fusion-00c508b-parent-perf-bs32-host79-20261206-v1/expert/group-BS32/dispatch-state.json')
v=json.loads(prior.read_text())
assert v['revision']=='00c508b0af8eadf915a0bfab2f079c47d905ca83' and v['status']=='PASSED_32' and len(v['runs'])==1 and v['runs'][0]['status']=='PASS' and v['runs'][0]['post_idle'] is True,'Formal00c parent perf not released; no build during sampling'
