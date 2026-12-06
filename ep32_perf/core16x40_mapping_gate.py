
import re
m=subprocess.run(['npu-smi','info','-m'],capture_output=True,text=True,timeout=20)
(PREFLIGHT/'mapping.txt').write_text(m.stdout+m.stderr)
ids=[int(x.split()[0]) for x in m.stdout.splitlines() if len(x.split())>=5 and all(y.isdigit() for y in x.split()[:4])]
assert m.returncode==0 and sorted(ids)==list(range(16)), 'Mapped16 devices not proven'
for device in range(16):
 h=subprocess.run(['npu-smi','info','-t','health','-i',str(device)],capture_output=True,text=True,timeout=10)
 (PREFLIGHT/('health-'+str(device)+'.txt')).write_text(h.stdout+h.stderr)
 assert h.returncode==0 and re.search(r'Health Status\s*:\s*OK',h.stdout), 'Device health gate failed'
prior=pathlib.Path('/root/deepep-build-validation/probe-quant-fused-c93976d-baseline-perf-bs64-host79-20261206-v3/expert/group-BS64/dispatch-state.json')
v=json.loads(prior.read_text())
assert v['revision']=='c93976d418b96ab41a710fe754ca38509233dd95' and v['status']=='PASSED_64' and len(v['runs'])==1 and v['runs'][0]['status']=='PASS' and v['runs'][0]['post_idle'] is True,'Required c939 BS64 baseline missing or not released; no candidate build'
