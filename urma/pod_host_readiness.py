"""只读核对八节点裸机编译与加载依赖；不运行Docker、不安装软件、不查询或初始化NPU。"""
import argparse
import concurrent.futures
import json
from pathlib import Path

from pod_transport import PodTransport

REMOTE=r'''
import ctypes,json,os,pathlib,platform,re,shutil,subprocess,sys
roots=[pathlib.Path(p) for p in ('/usr/local/Ascend/cann-9.3.0','/usr/local/Ascend/ascend-toolkit/latest')]
root=next((p.resolve() for p in roots if (p/'set_env.sh').is_file()),None)
env=dict(os.environ)
r=dict(status='OBSERVED',architecture=platform.machine(),python_version=platform.python_version(),
       npu_test_run=False,npu_initialized=False,docker_used=False,cann_root=str(root) if root else None)
if root:
 p=subprocess.run(['bash','-c','source "$1" >/dev/null 2>&1; env -0','check',str(root/'set_env.sh')],capture_output=True,timeout=12)
 r['environment_source_exit']=p.returncode
 if p.returncode==0:env.update(dict(part.split('=',1) for part in p.stdout.decode().split('\0') if '=' in part))
 r['cann_files']={name:(root/name).exists() for name in ('include/acl/acl.h','include/pto/comm/async/urma/urma_types.hpp',
  'aarch64-linux/include/driver','bin/bisheng','bin/ccec','lib64/libascendcl.so','opp')}
 r['versions']={}
 for path in (root/'aarch64-linux/ascend_toolkit_install.info',pathlib.Path('/usr/local/Ascend/driver/version.info')):
  r['versions'][str(path)]=[line.strip() for line in path.read_text().splitlines() if '=' in line and line.split('=',1)[0].strip().lower() in ('version','innerversion')] if path.is_file() else []
r['tools']={}
for name in ('cmake','g++','make','bash','bisheng','ccec','python3','mindcluster-tools'):
 path=shutil.which(name,path=env.get('PATH'));row=dict(path=path)
 if path and name in ('cmake','g++','bisheng','python3'):
  try:
   p=subprocess.run([path,'--version'],env=env,capture_output=True,text=True,timeout=10)
   row.update(exit_code=p.returncode,version=p.stdout.splitlines()[0][:150] if p.stdout.splitlines() else None)
  except (OSError,subprocess.TimeoutExpired) as exc:row['error_type']=type(exc).__name__
 r['tools'][name]=row
paths=['/usr/local/Ascend/driver/lib64/driver','/usr/local/Ascend/driver/lib64/common','/usr/lib64']
if root:paths += [str(root/'lib64'),str(root/'aarch64-linux/lib64')]
env['LD_LIBRARY_PATH']=':'.join(paths+[env.get('LD_LIBRARY_PATH','')])
code="""import ctypes,json,re
result={}
for name in ('libascendcl.so','libruntime.so','liburma.so','liburma_common.so','libhrn5.so'):
 try:ctypes.CDLL(name);result[name]={'loaded':True}
 except OSError as exc:
  missing=re.search(r'([A-Za-z0-9_.+-]+\\.so(?:\\.[0-9]+)*): cannot open',str(exc))
  result[name]={'loaded':False,'missing_dependency':missing.group(1) if missing else None}
print(json.dumps(result))
"""
p=subprocess.run([sys.executable,'-c',code],env=env,capture_output=True,text=True,timeout=15)
r['library_probe_exit']=p.returncode
r['libraries']=json.loads(p.stdout) if p.returncode==0 else {}
r['device_files']={name:os.access(name,os.R_OK|os.W_OK) for name in ['/dev/davinci'+str(i) for i in range(8)]+['/dev/davinci_manager','/dev/uburma','/dev/hisi_hdc']}
r['tmp_free_gib']=round(shutil.disk_usage('/tmp').free/(1<<30),2)
r['driver_headers_present']=pathlib.Path('/usr/local/Ascend/driver/kernel/inc').is_dir()
r['rootinfo_present']=pathlib.Path('/etc/hccl_rootinfo.json').is_file()
r['build_prerequisites_present']=bool(root and r['cann_files']['include/acl/acl.h'] and r['cann_files']['include/pto/comm/async/urma/urma_types.hpp'] and all(r['tools'][name]['path'] for name in ('cmake','g++','make','bisheng','python3')))
r['runtime_libraries_load']=bool(r['libraries']) and all(v['loaded'] for v in r['libraries'].values())
print(json.dumps(r))
'''


def main(args):
    work=Path.cwd()/'nightly-host-readiness';transport=PodTransport(args,work)
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        rows=list(pool.map(lambda node:transport.call(node,REMOTE,100,'host-readiness'),range(8)))
    report=dict(scope='read-only bare-metal dependency inventory; no Docker, installation, build or NPU operation',
                status='OBSERVED',nodes=rows,all_prerequisites_present=all(row.get('build_prerequisites_present') and row.get('runtime_libraries_load') for row in rows))
    (work/'summary.json').write_text(json.dumps(report,indent=2));print(json.dumps(report))
    return 0


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    raise SystemExit(main(json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))))
