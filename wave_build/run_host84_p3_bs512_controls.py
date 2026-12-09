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
source=source.replace('measurements-postreboot-screen-v1','measurements-p3-bs512-screen-v1')
source=source.replace('bs=256','bs=512').replace('BS256','BS512')
source=source.replace("s=(HERE/file).read_text();", "s=(HERE/file).read_text().replace('assert bs==256','assert bs==512');")
compile(source,'bs512-controls','exec')
exec(source,dict(__file__=str(HERE/'run_step1_four_bs256_host84.py'),__name__='__main__'))
