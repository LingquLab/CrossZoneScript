"""Read completed 64P attempt evidence without relaunching device work."""
import concurrent.futures
import json
import smoke64_843 as driver

CHECK = r'''
import json,re,subprocess
from pathlib import Path
r=Path(RUN); ranks=[]
for err in sorted((r/'torchrun-logs').rglob('stderr.log')):
 out=err.with_name('stdout.log')
 stages=[]
 if out.exists():
  for line in out.read_text(errors='replace').splitlines():
   try:row=json.loads(line)
   except ValueError:continue
   if isinstance(row,dict) and 'stage' in row:stages.append({k:row[k] for k in ('rank','stage','sample','repetitions') if k in row})
 lines=err.read_text(errors='replace').splitlines()
 errors=[line[:500] for line in lines if re.search(r'Error|Exception|Assertion|failed|Fatal|fault|timed out|No space|unsupported',line,re.I)]
 ranks.append(dict(local_rank=err.parent.name,last_stages=stages[-4:],errors=errors[-5:],stderr_bytes=err.stat().st_size))
receipt=json.loads((r/'node-result.json').read_text()) if (r/'node-result.json').exists() else None
p=subprocess.run(['ps','-eo','pid,args'],capture_output=True,text=True,timeout=10)
processes=[line[:350] for line in p.stdout.splitlines() if RUN in line and ('/benchmark.py' in line or '-m torch.distributed.run' in line) and 'python3 -c' not in line]
results=r/'results'
print(json.dumps(dict(node_result=receipt,rank_details=ranks,task_processes=processes,
 correctness_files=len(list(results.glob('rank*/correctness.json'))),
 clock_validation_files=len(list(results.glob('rank*/clock_validation.json'))),
 metadata_files=len(list(results.glob('rank*/metadata.json'))),
 kernel_csv_files=len(list(results.rglob('kernel_details*.csv'))))))
'''

if __name__ == '__main__':
    control = driver.ROOT / 'kernel64-01-control'
    assert (control / 'launched.json').exists()
    exits = json.loads((control / 'launch-result.json').read_text())
    driver.ROOT = control
    driver.RUN = driver.REMOTE + '/kernel64-01'
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        hosts = list(pool.map(lambda alias: dict(alias=alias, **driver.remote(
            alias, driver.bind(CHECK), alias+'-kernel-diagnose', 60)), driver.HOSTS))
    report = dict(read_only=True,launch_exits=exits,hosts=hosts,tests_repeated=False)
    (control / 'failure-diagnostic.json').write_text(json.dumps(report,indent=2))
    if len(json.dumps(report).encode()) > 60000:
        for host in hosts:
            for rank in host['rank_details']:
                rank['errors'] = [line[:280] for line in rank['errors'][-1:]]
                rank['last_stages'] = rank['last_stages'][-2:]
    assert len(json.dumps(report).encode()) <= 60000, 'Read saved diagnostic with narrower fields'
    print(json.dumps(report))
