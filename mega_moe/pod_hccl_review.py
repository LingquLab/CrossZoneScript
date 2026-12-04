#!/usr/bin/env python3
"""核对官方 HCCL 输出的校验汇总语义，并读取资格测试后的设备占用，不重跑测试。"""
import json
import logging
from pathlib import Path
import shlex
from pod_common import connect
from pod_deploy_build import REVISION

REMOTE_SOURCE = r'''
from pathlib import Path
import json,re,subprocess
root=Path('/usr/local/Ascend/cann-9.2.0/tools/hccl_test')
snippets=[]
patterns=[r'check_result',r'MPI_(?:Allreduce|Reduce|Gather|Allgather)',r'checkResult|checkRet|check_result|CheckResult']
for base in [root/'common',root/'opbase_test']:
    for p in sorted(base.rglob('*')):
        if not p.is_file() or p.suffix not in {'.cpp','.cc','.c','.h','.hpp'} or p.stat().st_size>262144:
            continue
        lines=p.read_text(errors='replace').splitlines()
        for i,line in enumerate(lines):
            if any(re.search(pattern,line) for pattern in patterns):
                start=max(0,i-3)
                snippets.append({'file':str(p),'line':start+1,'excerpt':lines[start:start+8]})
                if len(snippets)>=12:break
        if len(snippets)>=12:break
    if len(snippets)>=12:break
print(json.dumps({'correctness_source_snippets':snippets},ensure_ascii=False))
'''


def main():
    logging.disable(logging.CRITICAL)
    root=Path.cwd()/'urma-bench'/REVISION
    for index in [0,1]:
        client=connect(index)
        try:
            if index==0:
                stdin,out,err=client.exec_command('timeout -k 3 20 python3 -',timeout=30)
                stdin.write(REMOTE_SOURCE)
                stdin.flush()
                stdin.channel.shutdown_write()
                data,errors=out.read(40000),err.read(8192)
                code=out.channel.recv_exit_status()
                (root/'hccl-correctness-source.json').write_bytes(data)
                assert code==0 and not errors
                print(json.dumps(json.loads(data),ensure_ascii=False))
            _,out,err=client.exec_command('timeout -k 3 10 npu-smi info -t proc-mem -i 0',timeout=20)
            text=out.read(4096).decode('utf-8','replace')
            errors=err.read(4096)
            code=out.channel.recv_exit_status()
            result={'host_index':index,'device':0,'query_exit':code,'output':text,'stderr_bytes':len(errors)}
            (root/('post-hccl-device%d.json'%index)).write_text(json.dumps(result))
            print(json.dumps({'post_hccl_occupancy':result}))
            assert code==0 and not errors
        finally:
            client.close()
    return 0


if __name__=='__main__':
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps({'stage':'hccl_result_review','error_type':type(exc).__name__}))
        raise SystemExit(2)
