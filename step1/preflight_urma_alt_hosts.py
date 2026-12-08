"""Inspect only .79 and .188, without tests, resets, or process signals."""
import concurrent.futures,json,subprocess
from pathlib import Path
from transport import find_ssh
here=Path(__file__).resolve().parent
code=(here/'remote_urma_alt_preflight.py').read_text();health=(here/'health.py').read_text()
def inspect(host):
 try:
  pref=find_ssh(host)
  # Pass the pinned health helper as a Python literal, avoiding remote file mutation.
  wrapped='import sys\nsys.argv=["preflight",'+repr(host)+',"unused"]\n'+code.replace('health_source=Path(sys.argv[2]).read_text();','health_source='+repr(health)+';')
  p=subprocess.run([*pref,'python3 -'],input=wrapped,capture_output=True,text=True,timeout=150)
  Path('urma-alt-'+host.rsplit('.',1)[1]+'.stdout.log').write_text(p.stdout)
  Path('urma-alt-'+host.rsplit('.',1)[1]+'.stderr.log').write_text(p.stderr)
  assert p.returncode==0,'Read-only remote inventory failed'
  return json.loads(p.stdout)
 except Exception as exc:return dict(host=host,status='INDETERMINATE',error_type=type(exc).__name__)
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(inspect,['90.90.93.79','90.90.93.188']))
report=dict(read_only=True,device_launch=False,environments=rows)
Path('urma-alt-hosts-preflight.json').write_text(json.dumps(report,indent=2))
text=json.dumps(report,ensure_ascii=True,separators=(',',':'));assert len(text.encode())<3800
print(text)
