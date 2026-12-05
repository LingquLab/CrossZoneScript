#!/usr/bin/env python3
# Copyright (c) 2026 TileXR Project.
"""验证已有 Python 的实际导入及编译器和 SDK 前置条件，不启动设备算子。"""
import json
import logging
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'urma48'))
from deploy_run import connect_recovery, remote


def main():
    logging.disable(logging.CRITICAL)
    sys.path.insert(0,str(Path.cwd().parent/'9892bfb4-9139-485f-b1c8-82657febd9e8'/'urma-bench'/'ssh-deps'))
    rows=[]
    code=r'''import json,pathlib,subprocess,shlex
root=pathlib.Path('/usr/local/Ascend/cann-9.2.0')
checks=[]
probe="import json,sys,torch,torch_npu; print(json.dumps({'python_version':sys.version.split()[0],'torch':torch.__version__,'torch_npu':torch_npu.__version__,'cxx11_abi':torch.compiled_with_cxx11_abi()}))"
prefix='source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null 2>&1; '
for env in ('LQtest_310_271','megamoe_zyx'):
    python='/home/anaconda3/envs/'+env+'/bin/python'
    try:
        p=subprocess.run(['bash','-c',prefix+shlex.join([python,'-c',probe])],capture_output=True,text=True,timeout=60)
        row={'environment':env,'exit_code':p.returncode,'stderr_bytes':len(p.stderr.encode())}
        if p.returncode==0:
            found=[s for s in p.stdout.splitlines() if s.startswith('{')]
            row['versions']=json.loads(found[-1])
        else:
            row['error_classes']=[s for s in ('ImportError','ModuleNotFoundError','OSError','RuntimeError') if s in p.stderr]
        checks.append(row)
    except (OSError,subprocess.TimeoutExpired,ValueError,IndexError) as exc:
        checks.append({'environment':env,'probe_error':type(exc).__name__})
source='#include <format>\nint main(){auto s=std::format("{}",1);}\n'
p=subprocess.run(['g++','-std=c++20','-x','c++','-fsyntax-only','-'],input=source,capture_output=True,text=True,timeout=15)
compiler={'std_format_supported':p.returncode==0,'exit_code':p.returncode,
          'format_header_missing':'format: No such file' in p.stderr}
headers={name: (root/'include'/name).is_file() for name in
    ('aclnnop/aclnn_gemm_syrk.h','hcomm/hcomm_res.h','hccl/hccl_rank_graph.h')}
other_toolkits=[p.name for p in pathlib.Path('/usr/local/Ascend').iterdir()
                if p.is_dir() and ('cann' in p.name or 'toolkit' in p.name)]
print(json.dumps({'python_imports':checks,'compiler':compiler,'sdk_headers':headers,'installed_toolkit_directories':other_toolkits}))
'''
    for node in (0,1):
        row={'node':node}
        try:
            with connect_recovery(node,[]) as client:
                row.update(remote(client,code,160))
        except Exception as exc:row['error_type']=type(exc).__name__
        rows.append(row)
    root=Path.cwd()/'deep-urma-functional'/'9c1568875cde68b6946ca6093360cd876f2122e2'
    (root/'compatibility.json').write_text(json.dumps(rows,indent=2),encoding='utf-8')
    print(json.dumps({'nodes':rows,'operator_started':False}),flush=True)
    # 本任务检查并报告兼容性；负面的编译能力结论也作为成功收集的证据返回。
    return 0 if all('error_type' not in row for row in rows) else 2


if __name__=='__main__':
    raise SystemExit(main())
