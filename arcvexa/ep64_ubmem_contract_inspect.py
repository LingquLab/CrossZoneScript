"""只读比较180现有三套HCOMM的UB_MEM端点和通道实现标识，不加载库、不运行NPU。"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys


REMOTE = r'''
import hashlib,json,re,subprocess
from pathlib import Path
roots=['/home/Ascend/cann-9.2.0','/home/00949074/cann/cann-9.1.T560','/usr/local/Ascend/cann-9.2.0']
rows=[]
for value in roots:
    root=Path(value)
    lib=root/'aarch64-linux/lib64/libhcomm.so'
    row=dict(root=value,exists=lib.is_file())
    if not lib.is_file():
        rows.append(row);continue
    with lib.open('rb') as f: row['sha256']=hashlib.file_digest(f,'sha256').hexdigest()
    header=root/'aarch64-linux/include/hcomm/hcomm_res_defs.h'
    text=header.read_text(errors='replace')
    row['ubmem_enum']=[s.strip()[:160] for s in text.splitlines() if re.search(r'COMM_PROTOCOL_UB_MEM\s*=',s)][:2]
    p=subprocess.run(['nm','-D','-C','--defined-only',str(lib)],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=30)
    assert p.returncode==0
    symbols=p.stdout.decode(errors='replace').splitlines()
    wanted=['UbMemEndpoint::GetServerSocketContext','Endpoint::GetServerSocketContext','AivUbMemChannel::ParseInputParam','UbMemEndpoint::Init','HcommEndpointGetListenPort']
    row['contract_symbols']={name:[s[:260] for s in symbols if name in s][:2] for name in wanted}
    strings=subprocess.run(['strings',str(lib)],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=30)
    assert strings.returncode==0
    text=strings.stdout.decode(errors='replace')
    row['listen_port_rejection_present']='endpoint does not support get listen port' in text
    info=root/'share/info/hcomm/version.info'
    row['version']=[s for s in info.read_text().splitlines() if s.startswith(('Version=','timestamp='))] if info.is_file() else []
    rows.append(row)
print(json.dumps(dict(inspection_complete=True,read_only=True,host='141.61.54.180',libraries=rows,npu_tests_run=False)))
'''


def main(prefix='ep64-ubmem-contract-inspect', remote_timeout=210):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file',type=Path,help='Bridge参数JSON，必须为空对象')
    args=parser.parse_args()
    if args.args_file:
        assert json.loads(args.args_file.read_text(encoding='utf-8'))=={}
    base=Path.cwd()
    context=json.loads((base/'arcvexa-green-deploy-context.json').read_text(encoding='utf-8'))
    key=next(p for p in (Path(context['private_key_path']).parent/'npass_id_rsa',base/'npass_id_rsa',
                        Path.home()/'.ssh/npass_id_rsa',Path.home()/'npass_id_rsa') if p.is_file())
    env=dict(os.environ)
    env['PATH']=str(Path(context['ssh']).parent)+os.pathsep+env.get('PATH','')
    with (base/(prefix+'.log')).open('wb') as log:
        p=subprocess.run([context['ssh'],'-T','-i',str(key),'-o','IdentitiesOnly=yes','-o','BatchMode=yes',
            '-o','ConnectTimeout=12','root@141.61.54.180','python3 -B -'],input=REMOTE.encode(),env=env,
            stdout=subprocess.PIPE,stderr=log,timeout=remote_timeout)
        log.write(p.stdout)
    assert p.stdout,'missing_ubmem_report_read_saved_log_no_replay'
    report=json.loads(p.stdout)
    (base/(prefix+'.json')).write_text(json.dumps(report,indent=2),encoding='utf-8')
    if p.returncode:
        compact={k:report[k] for k in ('status','failed_stage','reason','error_type','device_probe_started','folder','ranks') if k in report}
        if report.get('error_excerpt'):
            compact['error_excerpt']=report['error_excerpt'][:3]
        assert len(json.dumps(compact).encode())<=2900,'read_saved_probe_report_with_smaller_output'
        print(json.dumps(compact),file=sys.stderr)
        raise SystemExit(1)
    print(json.dumps(report))


if __name__=='__main__':
    main()
