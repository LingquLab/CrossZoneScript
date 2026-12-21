"""Inspect offline compiler/runtime components without executing their installers."""
import json
import os
from pathlib import Path
import subprocess

REMOTE = r'''
import hashlib,json,os,pathlib,re,shutil,subprocess,time
JOB='ma-job-4a055577-8d4d-4c2e-a34c-d063605b2f9b'
assert os.environ.get('MA_JOB_NAME')==JOB, 'Job binding mismatch'
root=pathlib.Path('/tmp/tilexr/hapi-dhp')/JOB/'pkg_unpack/cann930-inspection'
root.mkdir(parents=True,exist_ok=True)
shared=pathlib.Path('/mnt/sfsturbo/tilexr/shared/pkgs/Ascend-cann-toolkit_9.3.0-beta.2_linux-aarch64.run')
local=root/shared.name
expected='abbde363176ed2bebcce0321952073c348bc7651cba49ae301878456f8710cfb'
def sha(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        for b in iter(lambda:f.read(8*1024*1024),b''):h.update(b)
    return h.hexdigest()
if not local.exists():
    temp=local.with_suffix('.part')
    assert not temp.exists(), 'Interrupted package copy requires inspection'
    shutil.copyfile(shared,temp)
    assert sha(temp)==expected, 'Toolkit bytes changed'
    temp.rename(local)
assert sha(local)==expected
destination=root/'toolkit-bundle'
receipt=root/'extract-result.json'
report={'job':JOB,'local_root':str(root),'installer_executed':False,'npu_launched':False}
if receipt.is_file():
    prior=json.loads(receipt.read_text())
    assert prior.get('extract_exit')==0 and destination.is_dir(), 'Prior extraction requires inspection'
    report['extract_exit']=0
elif destination.exists():
    raise RuntimeError('Extraction directory exists without receipt; inspect, do not overwrite')
else:
    start=time.monotonic()
    with (root/'extract.log').open('wb') as out:
        p=subprocess.run(['bash',str(local),'--noexec','--extract='+str(destination)],stdout=out,
                         stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL,timeout=300)
    report.update(extract_exit=p.returncode,extract_seconds=round(time.monotonic()-start,2))
    receipt.write_text(json.dumps(report)+'\n')
    assert p.returncode==0, 'Archive extraction failed; see extract.log'
entries=[]
metadata=[]
for directory,dirs,files in os.walk(destination):
    relative=pathlib.Path(directory).relative_to(destination)
    if len(relative.parts)>=3:dirs[:]=[]
    for name in files:
        path=pathlib.Path(directory)/name
        if len(entries)<40 and (name.endswith(('.run','.tar.gz','.tar.xz','.tar.bz2')) or len(relative.parts)==0):
            entries.append({'file':str(path.relative_to(destination)),'bytes':path.stat().st_size})
        if len(metadata)<10 and name in ['version.info','version.cfg','scene.info','install.info','version_check.info'] and path.stat().st_size<65536:
            lines=[s.strip()[:180] for s in path.read_text(errors='replace').splitlines() if re.search(r'(?i)(version|driver|firmware|arch|os=|package)',s)]
            metadata.append({'file':str(path.relative_to(destination)),'fields':lines[:8]})
report['bundle_files']=entries
report['metadata']=metadata
report['cxx']=[]
for compiler in ['g++','c++','/mnt/sfsturbo/tilexr/shared/gcc13/usr/bin/g++','/mnt/sfsturbo/tilexr/shared/gcc13/bin/aarch64-linux-gnu-g++']:
    resolved=shutil.which(compiler)
    if resolved:
        p=subprocess.run([resolved,'--version'],capture_output=True,text=True,timeout=8)
        report['cxx'].append({'path':resolved,'exit':p.returncode,'version':p.stdout.splitlines()[0] if p.stdout else p.stderr[:100]})
report['system_cann']=str(pathlib.Path('/usr/local/Ascend/ascend-toolkit/latest').resolve())
(root/'inspection.json').write_text(json.dumps(report,indent=2)+'\n')
text=json.dumps(report,separators=(',',':'))
assert len(text.encode())<5500
print(text)
'''


def main():
    ssh=Path(os.environ.get('SystemRoot','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    argv=[str(ssh),'-o','BatchMode=yes','-o','IdentitiesOnly=yes','-o','ConnectTimeout=10',
          '-o','StrictHostKeyChecking=accept-new','-i','C:/Users/d00943142/.ssh/public_huabei3_fp8.pem',
          '-p','31139','root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com','python3 -']
    p=subprocess.run(argv,input=REMOTE,capture_output=True,text=True,timeout=400)
    logs=Path.cwd()/'toolkit-inspection';logs.mkdir(exist_ok=True)
    (logs/'stdout.log').write_text(p.stdout,encoding='utf-8')
    (logs/'stderr.log').write_text(p.stderr,encoding='utf-8')
    print(json.dumps({'ssh_exit':p.returncode,'error':p.stderr[:300]}))
    for line in p.stdout.splitlines():
        if line.startswith('{'):print(line)
    return p.returncode


if __name__=='__main__':raise SystemExit(main())
