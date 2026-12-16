import os,pathlib,tempfile,subprocess as sp
def jump(script,timeout=50):
    creds=list((pathlib.Path(os.environ['LOCALAPPDATA'])/'GreenSSH').glob('ep64-*-8120.ssh.xml'))
    assert len(creds)==1
    host=creds[0].name.split('-')[1]
    with tempfile.TemporaryDirectory() as td:
        ask=pathlib.Path(td)/'ask.cmd'
        ask.write_text("""@echo off\r\npowershell.exe -NoProfile -NonInteractive -Command "$c=Import-Clixml -LiteralPath $env:EP_CRED; [Console]::WriteLine($c.GetNetworkCredential().Password)"\r\n""",encoding='ascii')
        env=dict(os.environ,SSH_ASKPASS=str(ask),SSH_ASKPASS_REQUIRE='force',DISPLAY='1',EP_CRED=str(creds[0]))
        r=sp.run(['ssh','-T','-p','8120','-o','StrictHostKeyChecking=yes','-o','NumberOfPasswordPrompts=1','-o','ConnectTimeout=12','root@'+host,'bash -s'],input=script.encode(),env=env,capture_output=True,timeout=timeout)
        return r
from link32 import prefix
import hashlib,base64,re
root=pathlib.Path(r'D:\00_项目\03_MegaMoE\1216乱序测试')
root.mkdir(parents=True,exist_ok=True)
tags=['184543f8','6d8121fe','2d3a05a9']
script=prefix+r"""
for i in 65 66 67 68; do
echo NODE$i
node $i docker exec -i megamoe_hzy_p257 bash -s <<'BODY'
for tag in 184543f8 6d8121fe 2d3a05a9; do
for f in run.log compile.log; do
p=/dev/shm/mte32-$tag/tests/$f
if test -f "$p"; then
echo "LOG $tag $f $(sha256sum "$p"|cut -d' ' -f1) $(base64 -w0 "$p")"
fi
done
done
BODY
done
"""
r=jump(script,120)
lines=[]
for row in r.stdout.splitlines():
    if re.fullmatch(rb'NODE6[5-8]',row): node=row.decode().lower()
    if not row.startswith(b'LOG '): continue
    _,tag,name,h,b=row.decode().split(' ',4)
    assert tag in tags and name in ['run.log','compile.log']
    data=base64.b64decode(b,validate=True)
    assert hashlib.sha256(data).hexdigest()==h
    dest=root/('R%d-mte32-%s'%(tags.index(tag)+1,tag))/node/name
    dest.parent.mkdir(parents=True,exist_ok=True)
    if not dest.exists(): dest.write_bytes(data)
    if dest.read_bytes()!=data: print('conflict',tag,node,name);continue
    lines.append(h+'  '+dest.relative_to(root).as_posix())
for t in tags:
    runs=[l for l in lines if t in l and l.endswith('run.log')]
    logs=b'\n'.join((root/l.split('  ')[1]).read_bytes() for l in runs)
    print(t,len(runs),'run',sum(t in l and l.endswith('compile.log') for l in lines),'compile',logs.count(b'bad_rows='),'reports',sum(map(int,re.findall(rb'samples=(\d+) bad_rows=',logs))),'rows')
manifest=root/'SHA256-mte32.txt'
if manifest.exists(): manifest=root/('SHA256-mte32-%d.txt'%len(lines))
manifest.write_text('\n'.join(lines)+'\n',encoding='ascii')
print('verified',len(lines),'ssh',r.returncode)
