
import re
m=subprocess.run(['npu-smi','info','-m'],capture_output=True,text=True,timeout=20)
(PREFLIGHT/'mapping.txt').write_text(m.stdout+m.stderr)
ids=[int(x.split()[0]) for x in m.stdout.splitlines() if len(x.split())>=5 and all(y.isdigit() for y in x.split()[:4])]
assert m.returncode==0 and sorted(ids)==list(range(16)), 'Mapped16 devices not proven'
for device in range(16):
 h=subprocess.run(['npu-smi','info','-t','health','-i',str(device)],capture_output=True,text=True,timeout=10)
 (PREFLIGHT/('health-'+str(device)+'.txt')).write_text(h.stdout+h.stderr)
 assert h.returncode==0 and re.search(r'Health Status\s*:\s*OK',h.stdout), 'Device health gate failed'
prior=pathlib.Path('/root/deepep-build-validation/smooth-expert-major-eac9827-noprof-host79-20261206-v1/expert/group-BS64/dispatch-state.json')
v=json.loads(prior.read_text())
assert v['status']=='STOPPED' and v['runs'][0]['post_idle'] is True,'Expert-major Expert64 failure not released'

out=pathlib.Path(v["runs"][0]["output"])
assert len(list((out/"case_00000/normal/clock_graph/dispatch").glob("rank_*/replay_00_failure.json")))==16,"Required saved replay records missing; no new build"
