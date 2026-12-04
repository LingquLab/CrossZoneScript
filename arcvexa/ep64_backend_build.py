"""通过临时单文件服务分发固定工具链并编译后端；默认仅 180，不运行 NPU 用例。"""
import argparse
import concurrent.futures
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import time

from ep64_preflight import HOSTS
from ep64_server_transfer import SERVER


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file',type=Path,help='Bridge 参数 JSON；支持 hosts/resume/build_only/cann_root/hcomm_compat_declaration/host_sysroot')
    parser.add_argument('--hosts',nargs='+',choices=HOSTS,default=[HOSTS[0]],help='目标主机；默认先构建 180')
    parser.add_argument('--resume',action='store_true',help='复用已只读核实的失败构建及完整工具链；默认关闭')
    parser.add_argument('--build-only',action='store_true',help='仅编译和生成 wheel，跳过产物执行、后端安装及导入验证；默认关闭')
    parser.add_argument('--cann-root',choices=['/usr/local/Ascend/cann-9.2.0','/home/Ascend/cann-9.2.0'],
                        default='/usr/local/Ascend/cann-9.2.0',help='本次构建使用的 SDK；默认系统 9.2.0')
    parser.add_argument('--hcomm-compat-declaration',action='store_true',help='对已验证导出真实符号的候选 SDK 补充厂商原型声明；默认关闭')
    parser.add_argument('--host-sysroot',action='store_true',help='让独立 GCC 使用主机 sysroot / 及系统链接目录；默认关闭')
    args=parser.parse_args()
    if args.args_file:
        config=json.loads(args.args_file.read_text(encoding='utf-8'))
        assert isinstance(config,dict) and not set(config)-{'hosts','resume','build_only','cann_root','hcomm_compat_declaration','host_sysroot'}
        for name in ('hosts','resume','build_only','cann_root','hcomm_compat_declaration','host_sysroot'):
            setattr(args,name,config.get(name,getattr(args,name)))
    assert all(type(getattr(args,name)) is bool for name in ('resume','build_only','hcomm_compat_declaration','host_sysroot'))
    assert args.cann_root in ('/usr/local/Ascend/cann-9.2.0','/home/Ascend/cann-9.2.0')
    assert not args.hcomm_compat_declaration or args.cann_root=='/home/Ascend/cann-9.2.0'
    assert isinstance(args.hosts,list) and args.hosts and len(set(args.hosts))==len(args.hosts) and set(args.hosts)<=set(HOSTS)
    base,scripts=Path.cwd(),Path(__file__).resolve().parent
    context=json.loads((base/'arcvexa-green-deploy-context.json').read_text(encoding='utf-8'))
    package=json.loads((base/'ep64-build-inputs-package.json').read_text(encoding='utf-8'))
    assert package['status']=='passed' and package['compiler']=='13.4.0' and package['glibc_target']=='2.28'
    key=next(p for p in (Path(context['private_key_path']).parent/'npass_id_rsa',base/'npass_id_rsa',
                        Path.home()/'.ssh/npass_id_rsa',Path.home()/'npass_id_rsa') if p.is_file())
    ssh=context['ssh']
    options=['-o','IdentitiesOnly=yes','-o','BatchMode=yes','-o','ConnectTimeout=15','-o','StrictHostKeyChecking=accept-new']
    env=dict(os.environ)
    env['PATH']=str(Path(ssh).parent)+os.pathsep+env.get('PATH','')
    archive_name=Path(package['archive']).name
    assert archive_name in ('gcc13-build-inputs.tar','gcc13-build-inputs-elfutils.tar')
    bindings=dict(DIGEST=package['sha256'],SIZE=package['size'],ALLOWED=args.hosts,ARCHIVE=package['archive'],
                  RESOURCE='/'+archive_name,PORT=24862,LIFETIME=1700)
    server_code='\n'.join(name+'='+repr(value) for name,value in bindings.items())+'\n'+SERVER
    inputs={key:package[key] for key in ('sha256','size','compiler_archive_sha256')}
    inputs['archive_basename']=archive_name
    compatibility=(scripts/'vendor/ep64-build/hcomm_remote_mems_compat.hpp').read_text(encoding='utf-8') if args.hcomm_compat_declaration else ''
    remote=('RESUME='+repr(args.resume)+'\nPACKAGE='+repr(inputs)+'\nBUILD_ONLY='+repr(args.build_only)+
            '\nCANN_ROOT='+repr(args.cann_root)+'\nHOST_SYSROOT='+repr(args.host_sysroot)+
            '\nHCOMM_COMPAT_HEADER='+repr(compatibility)+'\n'+
            (scripts/'ep64_backend_build_remote.py').read_text(encoding='utf-8')).encode()
    closed=False
    results=[]
    source_log_path=base/'ep64-cxx-http-source.log'
    with source_log_path.open('wb') as source_log:
        server=subprocess.Popen([ssh,'-T','-i',context['private_key_path'],*options,'root@141.62.19.18',
            '/usr/bin/python3.11 -u -B -c '+shlex.quote(server_code)],env=env,stdin=subprocess.PIPE,
            stdout=source_log,stderr=source_log)
        try:
            deadline=time.monotonic()+30
            ready=False
            while time.monotonic()<deadline:
                source_log.flush()
                if '"ready": true' in source_log_path.read_text(encoding='utf-8',errors='replace'):
                    ready=True
                    break
                if server.poll() is not None: break
                time.sleep(.2)
            assert ready, 'source_http_server_not_ready_read_saved_log'
            def build(host):
                path=base/('ep64-backend-build-'+host+'.log')
                with path.open('wb') as log:
                    try:
                        p=subprocess.run([ssh,'-T','-i',str(key),*options,'root@'+host,'python3 -B -'],
                            env=env,input=remote,stdout=subprocess.PIPE,stderr=log,timeout=1500)
                        log.write(p.stdout)
                        if p.stdout:
                            return dict(host=host,ssh_exit_code=p.returncode,**json.loads(p.stdout))
                        log.flush()
                        lines=path.read_text(encoding='utf-8',errors='replace').splitlines()
                        safe=[line for line in lines[-12:] if not re.search(r'password|secret|Authorization|PRIVATE KEY',line,re.I)]
                        return dict(host=host,status='failed',failed_stage='remote_build_transport',error_excerpt=safe[-5:])
                    except (ValueError,subprocess.TimeoutExpired) as error:
                        return dict(host=host,status='failed',failed_stage='remote_build_transport',error_type=type(error).__name__)
            with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
                results=list(pool.map(build,args.hosts))
        finally:
            server.stdin.close()
            try:
                server.wait(timeout=30)
                source_log.flush()
                closed=server.returncode==0 and '"server_closed": true' in source_log_path.read_text(encoding='utf-8',errors='replace')
            except subprocess.TimeoutExpired:
                server.terminate()
                server.wait(timeout=15)
    passed=len(results)==len(args.hosts) and all(row['status']=='passed' and row.get('ssh_exit_code')==0 for row in results) and closed
    report=dict(phase='ep64_deepep_build',hosts=results,temporary_server_closed=closed,npu_tests_run=False)
    (base/'ep64-backend-build-results.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    if passed: print(json.dumps(report))
    else:
        compact=[{key:row[key] for key in ('host','status','failed_stage','reason','error_type') if key in row} for row in results]
        errors=next((row.get('error_excerpt',[]) for row in results if row['status']!='passed'),[])
        print(json.dumps(dict(phase=report['phase'],hosts=compact,error_excerpt=errors[:4],temporary_server_closed=closed)),file=sys.stderr)
    return 0 if passed else 1


if __name__=='__main__': raise SystemExit(main())
