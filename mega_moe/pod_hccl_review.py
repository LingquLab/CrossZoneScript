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
import json,re,subprocess,os
root=Path('/usr/local/Ascend/cann-9.2.0/tools/hccl_test')
snippets=[]
source_files=[]
patterns=[r'"success"',r'verification_result',r'checkResult|checkRet',r'MPI|Allreduce|AllReduce|all_reduce|allgather']
for base in [root/'common',root/'opbase_test']:
    for p in sorted(base.rglob('*')):
        if p.name in {'hccl_check_buf_init.cc', 'hccl_check_buf_init.h'}:
            continue
        if not p.is_file() or p.suffix not in {'.cpp','.cc','.c','.h','.hpp','.cxx'} or p.stat().st_size>262144:
            continue
        source_files.append(str(p))
        lines=p.read_text(errors='replace').splitlines()
        hits=[i for i,line in enumerate(lines) if any(re.search(pattern,line) for pattern in patterns)]
        hits.sort(key=lambda i: 0 if '"success"' in lines[i] or 'verification_result' in lines[i] else 1)
        for i in hits[:3]:
            line=lines[i]
            if any(re.search(pattern,line) for pattern in patterns):
                start=max(0,i-3)
                snippets.append({'file':str(p),'line':start+1,'excerpt':lines[start:start+8]})
                if len(snippets)>=16:break
        if len(snippets)>=16:break
    if len(snippets)>=16:break
print(json.dumps({'source_files_inspected':source_files[:60],'correctness_source_snippets':snippets},ensure_ascii=False))
# 只返回与当前 SSH 来源相关的 root 认证事件计数，不返回原始日志或凭据。
client_ip=os.environ.get('SSH_CONNECTION','').split(' ')[0]
try:
    p=subprocess.run(['journalctl','-u','sshd','--since','-20min','--no-pager','-n','500'],capture_output=True,timeout=10)
    text=p.stdout.decode('utf-8','replace')
    if not text.strip() or '-- No entries --' in text:
        log=Path('/var/log/secure')
        if log.is_file():
            with log.open('rb') as stream:
                stream.seek(max(0,log.stat().st_size-131072))
                text=stream.read().decode('utf-8','replace')
    lines=[x for x in text.splitlines() if client_ip and client_ip in x and 'root' in x]
    flags={word:sum(word.lower() in x.lower() for x in lines) for word in ['Accepted password','Failed password','authentication failure','locked','expired','maximum authentication attempts','pam_faillock']}
    print(json.dumps({'auth_log_same_client_root_counts':flags,'matching_line_count':len(lines),'journal_exit':p.returncode}))
except Exception as exc:
    print(json.dumps({'auth_log_probe_error':type(exc).__name__}))
'''


def main():
    logging.disable(logging.CRITICAL)
    root=Path.cwd()/'urma-bench'/REVISION
    for index in [1]:
        client=connect(index)
        try:
            if index==1:
                stdin,out,err=client.exec_command('timeout -k 3 20 python3 -',timeout=30)
                stdin.write(REMOTE_SOURCE)
                stdin.flush()
                stdin.channel.shutdown_write()
                data,errors=out.read(40000),err.read(8192)
                code=out.channel.recv_exit_status()
                (root/'hccl-correctness-source.json').write_bytes(data)
                assert code==0 and not errors
                for line in data.decode('utf-8').splitlines():
                    print(json.dumps(json.loads(line),ensure_ascii=False))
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
