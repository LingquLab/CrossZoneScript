#!/usr/bin/env python3
# Copyright (c) 2026 TileXR Project.
"""检查指定 Pod 的 deepep_test 容器与构建依赖，不修改容器或启动算子。"""
import json
import logging
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'urma48'))
from deploy_run import connect_recovery, remote


def main():
    logging.disable(logging.CRITICAL)
    sys.path.insert(0,str(Path.cwd().parent/'9892bfb4-9139-485f-b1c8-82657febd9e8'/'urma-bench'/'ssh-deps'))
    inside=r'''import json,pathlib,os,shutil,subprocess,sys
row={'python':sys.executable,'python_version':sys.version.split()[0],
     'ascend_home':os.environ.get('ASCEND_HOME_PATH'),'cxx':os.environ.get('CXX')}
probe="import json,torch,torch_npu; print(json.dumps({'torch':torch.__version__,'torch_npu':torch_npu.__version__,'cxx11_abi':torch.compiled_with_cxx11_abi()}))"
p=subprocess.run([sys.executable,'-c',probe],capture_output=True,text=True,timeout=60)
row['torch_import_exit']=p.returncode
if p.returncode==0:
    lines=[s for s in p.stdout.splitlines() if s.startswith('{')]
    if lines:row['versions']=json.loads(lines[-1])
else:
    row['torch_error_classes']=[s for s in ('ImportError','ModuleNotFoundError','RuntimeError','OSError') if s in p.stderr]
compiler=shutil.which(os.environ.get('CXX','g++'))
row['compiler']=compiler
if compiler:
    p=subprocess.run([compiler,'-dumpfullversion'],capture_output=True,text=True,timeout=10)
    row['compiler_version']=p.stdout.strip()[:60]
    p=subprocess.run([compiler,'-std=c++20','-x','c++','-fsyntax-only','-'],
       input='#include <format>\nint main(){auto s=std::format("{}",1);}\n',capture_output=True,text=True,timeout=20)
    row['std_format_supported']=p.returncode==0
roots=[]
for path in (os.environ.get('ASCEND_HOME_PATH'),'/usr/local/Ascend/ascend-toolkit/latest','/usr/local/Ascend/cann'):
    if path and pathlib.Path(path).is_dir():
        root=pathlib.Path(path).resolve()
        if str(root) in [r['root'] for r in roots]:continue
        roots.append({'root':str(root),'headers':{name:any((root/base/name).is_file() for base in ('include','aarch64-linux/include'))
            for name in ('hcomm/hcomm_res.h','hccl/hccl_rank_graph.h','aclnnop/aclnn_gemm_syrk.h')},
            'bisheng':any((root/name).is_file() for name in ('bin/bisheng','tools/bisheng_compiler/bin/bisheng'))})
row['toolkits']=roots
row['git_available']=bool(shutil.which('git'))
row['workspace_exists']=pathlib.Path('/workspace').is_dir()
row['result_mount_exists']=pathlib.Path('/deepep-test').is_dir()
print(json.dumps(row))
'''
    code=r'''import json,subprocess,shlex
p=subprocess.run(['docker','inspect','deepep_test'],capture_output=True,text=True,timeout=15)
report={'container':'deepep_test','inspect_exit':p.returncode}
if p.returncode==0:
    info=json.loads(p.stdout)[0]
    report.update(running=info['State']['Running'],image=info['Config']['Image'],
                  mounts=[{'source':m['Source'],'destination':m['Destination'],'rw':m['RW']} for m in info.get('Mounts',[]) if m['Destination'] in ('/deepep-test','/workspace')])
    if report['running']:
        command='python3 -c '+shlex.quote(INSIDE)
        p=subprocess.run(['docker','exec','deepep_test','bash','-lc',command],capture_output=True,text=True,timeout=130)
        report['container_probe_exit']=p.returncode
        if p.returncode==0:
            lines=[s for s in p.stdout.splitlines() if s.startswith('{')]
            if lines:report['environment']=json.loads(lines[-1])
        else:
            report['probe_error_classes']=[s for s in ('command not found','ModuleNotFoundError','Permission denied','No such file') if s in p.stderr]
print(json.dumps(report))
'''.replace('INSIDE',repr(inside))
    rows=[]
    for node in (0,1):
        row={'node':node}
        try:
            with connect_recovery(node,[]) as client:row.update(remote(client,code,160))
        except Exception as exc:row['collection_error']=type(exc).__name__
        rows.append(row)
    root=Path.cwd()/'deep-urma-functional'/'9c1568875cde68b6946ca6093360cd876f2122e2'
    (root/'container-environment.json').write_text(json.dumps(rows,indent=2),encoding='utf-8')
    print(json.dumps({'nodes':rows,'operator_started':False}),flush=True)
    return 0 if all('collection_error' not in row for row in rows) else 2


if __name__=='__main__':
    raise SystemExit(main())
