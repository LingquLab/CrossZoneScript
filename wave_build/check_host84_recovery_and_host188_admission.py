"""Run independent host84 recovery and host188 admission reads concurrently."""
import concurrent.futures,json,subprocess,sys
from pathlib import Path
HERE=Path(__file__).resolve().parent
def execute(spec):
 name,entry,timeout=spec
 q=subprocess.run([sys.executable,str(HERE/entry)],capture_output=True,text=True,timeout=timeout)
 Path(name+'.stdout.log').write_text(q.stdout);Path(name+'.stderr.log').write_text(q.stderr)
 if q.returncode:return dict(subject=name,status='READ_FAILED',exit_code=q.returncode)
 try:return dict(subject=name,status='READ_COMPLETE',evidence=json.loads(q.stdout))
 except ValueError:return dict(subject=name,status='OUTPUT_UNAVAILABLE')
specs=[('host188-admission','read_host188_ready16_preflight.py',220),('host84-recovery','check_host84_critical_reboot_recovery.py',740)]
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(execute,specs))
text=json.dumps(dict(read_only=True,device_launch=False,results=results),separators=(',',':'));assert len(text.encode())<=4096;print(text)
assert all(r['status']=='READ_COMPLETE' for r in results),'Inspect saved per-host evidence without repeating successful reads'
