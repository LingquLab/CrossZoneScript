"""Read native CANN component layouts/constraints; do not install or launch devices."""
import json
import os
from pathlib import Path
import subprocess

REMOTE = r'''
import hashlib,json,os,pathlib,re,subprocess
JOB='ma-job-4a055577-8d4d-4c2e-a34c-d063605b2f9b'
assert os.environ.get('MA_JOB_NAME')==JOB
root=pathlib.Path('/tmp/tilexr/hapi-dhp')/JOB/'pkg_unpack/cann930-inspection'
bundle=root/'toolkit-bundle/run_package'
names=['cann-bisheng-compiler_9.3.0-beta.2_linux-aarch64.run','cann-asc-devkit_9.3.0-beta.2_linux-aarch64.run','cann-npu-runtime_9.3.0-beta.2_linux-aarch64.run']
results=[]
for name in names:
    package=bundle/name
    component=name.split('_')[0]
    dest=root/'components'/component
    receipt=root/(component+'-extract.json')
    row={'component':component,'root':str(dest),'installer_executed':False}
    if receipt.is_file():
        old=json.loads(receipt.read_text())
        assert old.get('extract_exit')==0 and dest.is_dir(), 'Incomplete prior extraction'
        row['extract_exit']=0
    else:
        assert not dest.exists(), 'Extraction directory exists without receipt'
        p=subprocess.run(['bash',str(package),'--help'],capture_output=True,text=True,timeout=15)
        text=p.stdout+p.stderr
        assert p.returncode==0 and '--extract' in text and '--noexec' in text, 'No safe extraction option'
        with (root/(component+'-extract.log')).open('wb') as out:
            p=subprocess.run(['bash',str(package),'--noexec','--extract='+str(dest)],stdin=subprocess.DEVNULL,
                             stdout=out,stderr=subprocess.STDOUT,timeout=90)
        row['extract_exit']=p.returncode
        receipt.write_text(json.dumps(row)+'\n')
        assert p.returncode==0, 'Component extraction failed'
    row['top_entries']=sorted(p.name for p in dest.iterdir())[:12]
    artifacts=[]
    metadata=[]
    for directory,dirs,files in os.walk(dest):
        rel=pathlib.Path(directory).relative_to(dest)
        if len(rel.parts)>=6:dirs[:]=[]
        for filename in files:
            path=pathlib.Path(directory)/filename
            if filename in ['bisheng','ld.lld','libascendcl.so','acl.h','kernel_operator.h','set_env.sh']:
                if len(artifacts)<12:artifacts.append(str(path.relative_to(dest)))
            if len(metadata)<5 and path.is_file() and path.stat().st_size<32768 and re.search(r'(?i)(version.*\.(info|cfg)|scene\.info|install\.info)$',filename):
                lines=[s.strip()[:140] for s in path.read_text(errors='replace').splitlines() if re.match(r'(?i)^\s*[^#;]*(version|driver|firmware|arch|package|compatible)',s)]
                metadata.append({'file':str(path.relative_to(dest)),'fields':lines[:5]})
    row['artifacts']=artifacts
    row['version_metadata']=metadata
    results.append(row)
report={'job':JOB,'components':results,'installer_executed':False,'npu_launched':False}
(root/'component-inspection.json').write_text(json.dumps(report,indent=2)+'\n')
for row in results:
    row['artifacts']=row['artifacts'][:6]
    row['version_metadata']=[{'file':v['file'],'fields':[s[:100] for s in v['fields'][:3]]} for v in row['version_metadata'][:2]]
text=json.dumps(report,separators=(',',':'))
assert len(text.encode())<6000
print(text)
'''


def main():
    ssh=Path(os.environ.get('SystemRoot','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    argv=[str(ssh),'-o','BatchMode=yes','-o','IdentitiesOnly=yes','-o','ConnectTimeout=10',
          '-o','StrictHostKeyChecking=accept-new','-i','C:/Users/d00943142/.ssh/public_huabei3_fp8.pem',
          '-p','31139','root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com','python3 -']
    p=subprocess.run(argv,input=REMOTE,capture_output=True,text=True,timeout=340)
    folder=Path.cwd()/'component-inspection';folder.mkdir(exist_ok=True)
    (folder/'stdout.log').write_text(p.stdout,encoding='utf-8')
    (folder/'stderr.log').write_text(p.stderr,encoding='utf-8')
    print(json.dumps({'ssh_exit':p.returncode,'error':p.stderr[:300]}))
    for line in p.stdout.splitlines():
        if line.startswith('{'):print(line)
    return p.returncode


if __name__=='__main__':raise SystemExit(main())
