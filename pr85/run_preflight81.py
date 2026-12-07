"""Use the existing protected transport without disclosing its configuration."""
import json,pathlib,runpy,subprocess
helper=pathlib.Path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py')
assert helper.is_file(), 'Verified transport helper missing; no SSH attempted'
h=runpy.run_path(str(helper))
pre=list(h['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('pr85-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-o','ServerAliveInterval=10']
code=pathlib.Path(__file__).with_name('preflight81_remote.py').read_text()
p=subprocess.run(pre+['root@90.90.93.81','/usr/bin/python3 -'],input=code,capture_output=True,text=True,timeout=330)
pathlib.Path('pr85-preflight81.transport.log').write_text(p.stdout+p.stderr)
assert p.returncode==0, 'Read-only preflight failed; inspect saved transport log, no automatic replay'
obj=json.loads(p.stdout.splitlines()[-1])
pathlib.Path('pr85-preflight81-result.json').write_text(json.dumps(obj,indent=2))
print(json.dumps(obj,separators=(',',':')))
