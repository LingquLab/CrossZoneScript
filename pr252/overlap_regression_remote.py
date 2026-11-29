"""Validate one group, partial/full windows, rollover and noncontiguous inputs."""
from pathlib import Path
import subprocess,sys,os,json,hashlib
root=Path('/home/ma-user/work/pr252-b12d6fac/ma-0')
cases=[('small',256,{},2),('partial',4096,{},2),('full',4608,{},2),
       ('rollover',4096,{'PR252_PACKET_TOKENS':'128'},2),
       ('mixed',4096,{'PR252_MIXED_ROUTES':'1'},2),
       ('sparse',4096,{'PR252_SHUFFLE_ROUTES':'1'},2)]
result={'revision':'e3c10684250afc8e53fc4ec235b200ed83e7dabe','cases':[],'status':'running'}
try:
    for label,rows,extra,samples in cases:
        name='overlap-regression-r1-'+label
        env=dict(os.environ,PR252_ROOTINFO_PATH=str(root/'rootinfo-eid-only.json'),**extra)
        p=subprocess.run([sys.executable,str(root/'dispatch_remote.py'),name,'pipeline-overlap','ccu',str(rows),str(samples)],env=env,capture_output=True,text=True,timeout=620)
        (root/(name+'.stdout')).write_text(p.stdout);(root/(name+'.stderr')).write_text(p.stderr)
        d=json.loads((root/'runs'/name/'result.json').read_text())
        entry={'case':name,'exitCode':p.returncode,'cleanupConfirmed':d['cleanupConfirmed'],'configurationRows':d.get('configurationRows',[])}
        result['cases'].append(entry)
        assert p.returncode==0 and d['cleanupConfirmed'],name
        (root/'overlap-regression-r1.json').write_text(json.dumps(result,indent=2))
    result['status']='passed'
except Exception as error:result.update(status='failed',errorClass=type(error).__name__,detail=str(error)[:600])
result['artifacts']={}
for variant in ('pipeline-reference','pipeline-overlap'):
    for pattern in (variant+'-probe',variant+'-install/lib*/libtile*.so*',variant+'-install/lib*/tilexr/kernels/*dispatch*urma*.o'):
        for path in root.glob(pattern):
            if path.is_file():result['artifacts'][str(path.relative_to(root))]=hashlib.sha256(path.read_bytes()).hexdigest()
(root/'overlap-regression-r1.json').write_text(json.dumps(result,indent=2))
print(json.dumps(result));raise SystemExit(0 if result['status']=='passed' else 1)
