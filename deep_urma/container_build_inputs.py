#!/usr/bin/env python3
# Copyright (c) 2026 TileXR Project.
"""核对容器内既有构建目录及 Python 打包依赖，不执行构建脚本或设备程序。"""
import json
import logging
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'urma48'))
from deploy_run import connect_recovery, remote


def main():
    logging.disable(logging.CRITICAL)
    sys.path.insert(0,str(Path.cwd().parent/'9892bfb4-9139-485f-b1c8-82657febd9e8'/'urma-bench'/'ssh-deps'))
    inside=r'''import hashlib,importlib.util,json,pathlib,subprocess
root=pathlib.Path('/deepep-test/ds-timer-build/main-timer')
report={'donor':str(root),'exists':root.is_dir(),
    'python_modules':{n:importlib.util.find_spec(n) is not None for n in ('pip','setuptools','wheel','ninja','tree_sitter','tree_sitter_cpp','tilelang')}}
if root.is_dir():
    shim=root/'shim_compat/format'
    report['format_shim_exists']=shim.is_file()
    if shim.is_file():report['format_shim_sha256']=hashlib.sha256(shim.read_bytes()).hexdigest()
    report['dependencies']={}
    for name in ('deep-jit','magic_enum'):
        p=root/'third-party'/name
        row={'include_exists':(p/'include').is_dir()}
        if (p/'.git').exists():
            r=subprocess.run(['git','-C',str(p),'rev-parse','HEAD'],capture_output=True,text=True,timeout=10)
            if r.returncode==0:row['revision']=r.stdout.strip()
        report['dependencies'][name]=row
    if shim.is_file():
        p=subprocess.run(['g++','-std=c++20','-I'+str(root/'shim_compat'),'-x','c++','-fsyntax-only','-'],
            input='#include <format>\nint main(){auto s=std::format("{}",1);}\n',capture_output=True,text=True,timeout=20)
        report['format_shim_compile_exit']=p.returncode
        report['format_shim_compile_pass']=p.returncode==0
p=subprocess.run(['git','ls-remote','--exit-code','https://gitcode.com/Yancy_/exp.git','refs/heads/codex/tilexr-urma-bench-deep'],capture_output=True,text=True,timeout=45)
report['branch_query_exit']=p.returncode
if p.returncode==0:
    report['branch_commit']=p.stdout.split()[0]
print(json.dumps(report))
'''
    # 内层源码中的字符串转义交给内层 Python 解析。
    code='''import json,subprocess,shlex
p=subprocess.run(['docker','exec','deepep_test','bash','-lc','python3 -c '+shlex.quote(INSIDE)],capture_output=True,text=True,timeout=100)
report={'container_exec_exit':p.returncode}
if p.returncode==0:
    rows=[s for s in p.stdout.splitlines() if s.startswith('{')]
    if rows:report['build_inputs']=json.loads(rows[-1])
else:report['stderr_bytes']=len(p.stderr.encode())
print(json.dumps(report))
'''.replace('INSIDE',repr(inside))
    rows=[]
    for node in (0,1):
        row={'node':node}
        try:
            with connect_recovery(node,[]) as client:row.update(remote(client,code,120))
        except Exception as exc:row['collection_error']=type(exc).__name__
        rows.append(row)
    root=Path.cwd()/'deep-urma-functional'/'9c1568875cde68b6946ca6093360cd876f2122e2'
    (root/'container-build-inputs.json').write_text(json.dumps(rows,indent=2),encoding='utf-8')
    print(json.dumps({'nodes':rows,'operator_started':False}),flush=True)
    return 0 if all('collection_error' not in row for row in rows) else 2


if __name__=='__main__':
    raise SystemExit(main())
