"""Validate MS gather with the existing reference runtime before performance."""
from pathlib import Path
import subprocess,sys,os,json,hashlib
root=Path('/home/ma-user/work/pr252-b12d6fac/ma-0');report=root/'ms-smoke-20261130-r1.json'
assert not report.exists()
result={'runtimeRevision':'5b333d56b6815f636fceaf8dc74f859c39040338',
        'probeRevision':'e3c10684250afc8e53fc4ec235b200ed83e7dabe','status':'running','cases':[]}
try:
    manifest=json.loads((root/'overlap-regression-r1.json').read_text())['artifacts']
    for rel,digest in manifest.items():
        if rel.startswith('pipeline-reference'):assert hashlib.sha256((root/rel).read_bytes()).hexdigest()==digest,rel
    for loops in (3,6):
        name='ms-smoke-20261130-r1-q%d-p56'%loops
        print('MS_SMOKE_START '+name,flush=True)
        env=dict(os.environ,PR252_ROOTINFO_PATH=str(root/'rootinfo-eid-only.json'),
                 PR252_MS_LOOPS=str(loops),PR252_MS_BANKS='2',PR252_PACKET_TOKENS='8')
        p=subprocess.run([sys.executable,str(root/'dispatch_remote.py'),name,'pipeline-reference','ccu','256','2'],
                         env=env,capture_output=True,text=True,timeout=620)
        (root/(name+'.stdout')).write_text(p.stdout);(root/(name+'.stderr')).write_text(p.stderr)
        d=json.loads((root/'runs'/name/'result.json').read_text())
        entry={'case':name,'exitCode':p.returncode,'cleanupConfirmed':d['cleanupConfirmed'],
               'configurationRows':d.get('configurationRows',[]),'rankChecks':d.get('rankChecks',[])}
        result['cases'].append(entry);report.write_text(json.dumps(result,indent=2))
        assert p.returncode==0 and d['cleanupConfirmed'],name
        assert all('msPerBank=14 ' in row and 'bankPerDataLoop=2 ' in row for row in d['configurationRows'])
        print('MS_SMOKE_PASS '+name,flush=True)
    result['status']='passed'
except Exception as error:result.update(status='failed',errorClass=type(error).__name__,detail=str(error)[:700])
finally:report.write_text(json.dumps(result,indent=2))
print(json.dumps(result),flush=True);raise SystemExit(0 if result['status']=='passed' else 1)
