"""Reuse prepared builds; fresh post-reboot BS256 screening controls."""
from pathlib import Path
HERE=Path(__file__).resolve().parent
source=(HERE/'run_step1_four_bs256_host84.py').read_text()
needle="runpy.run_path(str(HERE/'prepare_step1_baseline_host84.py'),run_name='__main__')"
assert source.count(needle)==1
source=source.replace(needle,'None  # Reuse the already PREPARED baseline build')
source=source.replace('ep16-gate0-step1-host84-bs256-v1','ep16-gate0-step1-host84-bs256-v2')
source=source.replace("root=parent/'measurements'","root=parent/'measurements-postreboot-screen-v1'")
needle=' return s\ncode=';assert source.count(needle)==1
source=source.replace(needle,""" if file=='remote_run_baseline_clockv2_bs256.py':
  assert s.count('warmup=10,iters=50,perf_tail=50')==1
  s=s.replace('warmup=10,iters=50,perf_tail=50','warmup=5,iters=20,perf_tail=20')
  assert s.count(\"'--warmup','10','--iters','50','--perf-tail','50'\")==1
  s=s.replace(\"'--warmup','10','--iters','50','--perf-tail','50'\",\"'--warmup','5','--iters','20','--perf-tail','20'\")
 else:s='BENCHMARK_SETTINGS=dict(warmup=5,iters=20,perf_tail=20)\\n'+s
 return s
code=""")
source=source.replace('measurements-postreboot-screen-v1','measurements-p4a-screen-v1')
source=source.replace("('baseline','baseline','urma',32,6),",'')
source=source.replace('/root/deepep-build-validation/ep16-p2p3-native-host84-bs256-v1/p3-build-clean-v1','/root/deepep-build-validation/ep16-wave-p4a-780f97e-host84-build-v1')
source=source.replace('b9eaad13e11e2f47f369e5e5ff8e216842ddd126','780f97e3e21c4e84fe7252c6c615bdf5e824afd2')
source=source.replace("len(d['cases'])==4","len(d['cases'])==3")
source=source.replace('step1-four.stdout.log','p4a-screen.stdout.log').replace('step1-four.stderr.log','p4a-screen.stderr.log')
compile(source,'p4a-screen','exec')
exec(source,dict(__file__=str(HERE/'run_step1_four_bs256_host84.py'),__name__='__main__'))
