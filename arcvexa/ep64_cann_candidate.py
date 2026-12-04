"""核验八机候选 SDK；180 对照原始头文件和公开厂商签名做编译链接检查，不执行 NPU。"""
import argparse
import concurrent.futures
import json
import os
from pathlib import Path
import subprocess
import sys

from ep64_preflight import HOSTS


# Signature source: CANN hcomm v9.2.0, commit 95dd5a3f4dd78d05b32fa7a679b8d16f5b3f2cea,
# src/base_comm/primitives/api_c_adpt/hcomm_channel_c_adpt.cc.
# This is a declaration-only probe against the real exported library, not a substitute implementation.
SIGNATURE='extern "C" HcommResult HcommChannelGetRemoteMems(ChannelHandle, uint32_t*, CommMem**, char***);'
REMOTE = r'''
import hashlib,json,os,signal,subprocess
from pathlib import Path
signal.alarm(150)
root=Path('/home/Ascend/cann-9.2.0')
expected='a84d76e3d408cfcdbff2662823cd3b049b7ea638eb8ed421f22f052efb46d6c8'
library=root/'aarch64-linux/lib64/libhcomm.so'
with library.open('rb') as stream: digest=hashlib.file_digest(stream,'sha256').hexdigest()
assert digest==expected, 'candidate_library_identity_mismatch'
p=subprocess.run(['nm','-D','--defined-only',str(library)],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=20)
assert p.returncode==0
names={line.rsplit(None,1)[-1].split('@')[0] for line in p.stdout.decode(errors='replace').splitlines() if line.strip()}
required=['HcommChannelGetRemoteMems','HcommEndpointGetDescNum','HcommEndpointGetDescs','HcommEndpointGetListenPort',
    'HcommEndpointCreate','HcommEndpointDestroy','HcommMemReg','HcommMemUnreg','HcommChannelCreate',
    'HcommChannelCreateWithConfig','HcommChannelConfigCreate','HcommChannelConfigSetInt',
    'HcommChannelConfigDestroy','HcommChannelDestroy','HcommChannelGetStatus']
headers=[]
for name in ('hcomm_res.h','hcomm_res_defs.h','hcomm_channel.h'):
    path=root/'include/hcomm'/name
    raw=path.read_bytes()
    headers.append(dict(name=name,sha256=hashlib.sha256(raw).hexdigest(),required_api_mentioned=b'HcommChannelGetRemoteMems' in raw))
version=root/'share/info/hcomm/version.info'
report=dict(status='passed',sdk_root=str(root),hcomm_sha256=digest,
    required_api_exported='HcommChannelGetRemoteMems' in names,missing_required_apis=sorted(set(required)-names),
    headers=headers,hcomm_version_fields=[line.strip() for line in version.read_text().splitlines()
        if line.startswith(('Version=','timestamp='))][:4],npu_tests_run=False)
if PROBE:
    base=Path('/home/c00996840/ai/ArcVexa')
    tool=base/'.arcvexa/toolchains/gcc13'
    compiler=tool/'bin/aarch64-conda-linux-gnu-c++'
    assert compiler.is_file()
    folder=base/'.arcvexa/probes/cann-20261015'
    folder.mkdir(parents=True,exist_ok=True)
    env=dict(os.environ)
    env['LD_LIBRARY_PATH']=str(tool/'lib')+':/home/anaconda3/envs/arc-vexa/lib:'+env.get('LD_LIBRARY_PATH','')
    baseline='#include <hcomm/hcomm_res.h>\nauto api = &HcommChannelGetRemoteMems;\nint main(){return api==nullptr;}\n'
    probes=[]
    for name,code in [('original_headers',baseline),('vendor_signature',baseline.replace('auto api',SIGNATURE+'\nauto api'))]:
        source=folder/(name+'.cpp')
        source.write_text(code)
        output=folder/name
        argv=[str(compiler),'-std=c++20','-I'+str(root/'include'),str(source),'-o',str(output),
            '-L'+str(root/'lib64'),'-Wl,-rpath,'+str(root/'lib64'),'-Wl,-rpath-link,'+str(root/'lib64'),'-lhcomm']
        with (folder/(name+'.log')).open('wb') as log:
            p=subprocess.run(['bash','-c','source "$1" >/dev/null || exit $?; shift; exec "$@"',
                'arcvexa-cann-probe',str(root/'set_env.sh'),*argv],env=env,stdout=log,stderr=log,timeout=60)
        probes.append(dict(name=name,compile_link_exit_code=p.returncode,binary_executed=False,log=str(folder/(name+'.log'))))
    report['compile_link_probes']=probes
    report['signature_source']='https://gitcode.com/cann/hcomm/blob/95dd5a3f4dd78d05b32fa7a679b8d16f5b3f2cea/src/base_comm/primitives/api_c_adpt/hcomm_channel_c_adpt.cc'
    if probes[-1]['compile_link_exit_code']!=0:
        report['status']='failed'
        text=Path(probes[-1]['log']).read_text(errors='replace')
        report['probe_errors']=[line[:260] for line in text.splitlines() if any(s in line for s in ('error:','undefined reference','not found','cannot find'))][-6:]
if report['missing_required_apis']: report['status']='failed'
print(json.dumps(report))
raise SystemExit(0 if report['status']=='passed' else 1)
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
        code='PROBE='+repr(host==HOSTS[0])+'\nSIGNATURE='+repr(SIGNATURE)+'\n'+REMOTE
        with (base/('ep64-cann-candidate-'+host+'.log')).open('wb') as log:
            p=subprocess.run([context['ssh'],'-T','-i',str(key),'-o','IdentitiesOnly=yes','-o','BatchMode=yes',
                '-o','ConnectTimeout=15','root@'+host,'python3 -B -'],env=env,input=code.encode(),
                stdout=subprocess.PIPE,stderr=log,timeout=175)
            log.write(p.stdout)
        if not p.stdout:
            return dict(host=host,status='failed',phase='transport_or_probe_setup',ssh_exit_code=p.returncode)
        return dict(host=host,ssh_exit_code=p.returncode,**json.loads(p.stdout))
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        hosts=list(pool.map(inspect,HOSTS))
    passed=all(h['status']=='passed' and h['ssh_exit_code']==0 for h in hosts)
    report=dict(status='passed' if passed else 'failed',hosts=hosts,npu_tests_run=False)
    (base/'ep64-cann-candidate.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    if passed:
        print(json.dumps(report))
    else:
        failed=[{k:h[k] for k in ('host','phase','missing_required_apis','compile_link_probes','probe_errors','ssh_exit_code') if k in h}
                for h in hosts if h['status']!='passed']
        print(json.dumps(dict(status='failed',failed_hosts=failed,saved_report='ep64-cann-candidate.json',npu_tests_run=False)),file=sys.stderr)
    return 0 if passed else 1


if __name__=='__main__':
    raise SystemExit(main())
