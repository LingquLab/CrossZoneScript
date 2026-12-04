"""只读比较代表目标机与旧源主机的 HCOMM 组件标识和传递头文件。"""
import argparse
import concurrent.futures
import json
import os
from pathlib import Path
import subprocess


REMOTE = r'''
import hashlib,json,re,signal,subprocess
from pathlib import Path
signal.alarm(90)
root=Path('/usr/local/Ascend/cann-9.2.0')
api='HcommChannelGetRemoteMems'
headers=[]
for name in ('hcomm_res.h','hcomm_channel.h','hcomm_res_defs.h'):
    path=root/'include/hcomm'/name
    if not path.is_file():
        headers.append(dict(name=name,exists=False)); continue
    raw=path.read_bytes()
    text=raw.decode(errors='replace')
    headers.append(dict(name=name,exists=True,path=str(path.resolve()),sha256=hashlib.sha256(raw).hexdigest(),
        required_api_mentioned=api in text,
        includes=re.findall(r'^\s*#include\s+([<\"][^>\"]+[>\"])',text,re.M)[:12],
        api_declaration=[line.strip()[:400] for line in text.splitlines() if api in line][:2]))
metadata=[]
for path in (root/'share/info/hcomm/version.info',root/'share/info/hccl/version.info',
             root/'version.cfg',Path('/usr/local/Ascend/driver/version.info')):
    if path.is_file():
        lines=[line.strip()[:220] for line in path.read_text(errors='replace').splitlines()
               if re.match(r'(?i)^(version|build|timestamp|arch|os|platform|package|release|git|commit|driver|firmware|ascend)\w*\s*[:=]',line.strip())]
        metadata.append(dict(path=str(path),fields=lines[:24]))
library=root/'lib64/libhcomm.so'
p=subprocess.run(['readelf','-n',str(library)],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=20)
ids=re.findall(r'Build ID:\s*([0-9a-fA-F]+)',p.stdout.decode(errors='replace'))
print(json.dumps(dict(inspection_complete=True,read_only=True,headers=headers,component_metadata=metadata,
    library_build_ids=ids,readelf_exit_code=p.returncode,npu_tests_run=False)))
'''


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file',type=Path,help='Bridge 参数 JSON；默认无参数，仅接受空对象')
    args=parser.parse_args()
    if args.args_file:
        assert json.loads(args.args_file.read_text(encoding='utf-8'))=={}
    base=Path.cwd()
    context=json.loads((base/'arcvexa-green-deploy-context.json').read_text(encoding='utf-8'))
    key=next(p for p in (Path(context['private_key_path']).parent/'npass_id_rsa',base/'npass_id_rsa',
                        Path.home()/'.ssh/npass_id_rsa',Path.home()/'npass_id_rsa') if p.is_file())
    env=dict(os.environ)
    env['PATH']=str(Path(context['ssh']).parent)+os.pathsep+env.get('PATH','')
    def inspect(host):
        reference=host=='141.62.19.18'
        with (base/('ep64-hcomm-components-'+host+'.log')).open('wb') as log:
            p=subprocess.run([context['ssh'],'-T','-i',context['private_key_path'] if reference else str(key),
                '-o','IdentitiesOnly=yes','-o','BatchMode=yes','-o','ConnectTimeout=15','root@'+host,
                '/usr/bin/python3.11 -B -' if reference else 'python3 -B -'],
                env=env,input=REMOTE.encode(),stdout=subprocess.PIPE,stderr=log,timeout=120)
            log.write(p.stdout)
        assert p.returncode==0 and p.stdout, 'read_only_component_inspection_failed'
        return dict(host=host,**json.loads(p.stdout))
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        hosts=list(pool.map(inspect,['141.61.54.180','141.62.19.18']))
    report=dict(inspection_complete=True,read_only=True,hosts=hosts,npu_tests_run=False)
    (base/'ep64-hcomm-components.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report))


if __name__=='__main__':
    main()
