#!/usr/bin/env python3
# Copyright (c) 2026 TileXR Project.
"""对比普通 SSH 与测试环境下的占用查询和产物身份，保留失败阶段。"""
import json
import logging
from pathlib import Path
import shlex
import sys

from pod_common import connect
from pod_deploy_build import REMOTE, REVISION
from pod_hccl_qualify import ENV


def main():
    logging.disable(logging.CRITICAL)
    old = Path.cwd().parent / "9892bfb4-9139-485f-b1c8-82657febd9e8"
    sys.path.insert(0, str(old / "urma-bench" / "ssh-deps"))
    root = Path.cwd() / "urma-bench"
    root.mkdir(exist_ok=True)
    probe = r'''import hashlib,json,pathlib,re,subprocess,sys
p=subprocess.run(['npu-smi','info','-t','proc-mem','-i','0'],capture_output=True,text=True,timeout=8)
report={'query_exit':p.returncode,'stdout_lines':p.stdout.splitlines()[:30],
        'query_stderr_bytes':len(p.stderr.encode()),
        'idle':p.returncode==0 and not p.stderr and 'No process in device.' in p.stdout and not re.search(r'Process id\s*:',p.stdout)}
root=pathlib.Path(sys.argv[1])
summary=root/'build-summary.json'
if summary.is_file():
    s=json.loads(summary.read_text())
    report['revision']=s.get('revision')
    report['profiles']=[b.get('profile') for b in s.get('builds',[])]
    report['builds']=[]
    for b in s.get('builds',[]):
        matches={}
        for name,digest in b.get('artifact_sha256',{}).items():
            path=root/'install-off'/name
            matches[name]=path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest()==digest
        report['builds'].append({'profile':b.get('profile'),'artifact_matches':matches})
else:
    report['summary_missing']=True
print(json.dumps(report))
'''
    for index in (3, 6):
        client = connect(index)
        try:
            for mode in ('plain', 'cann_mpi'):
                command = shlex.join(['python3', '-c', probe, REMOTE])
                if mode == 'cann_mpi':
                    command = 'bash -c ' + shlex.quote(ENV + command)
                stdin, out, err = client.exec_command('timeout -k 3 25 ' + command, timeout=35)
                stdin.close()
                raw, errors = out.read(24000), err.read(8192)
                code = out.channel.recv_exit_status()
                (root / f'pair36-environment-{index}-{mode}.stdout.log').write_bytes(raw)
                (root / f'pair36-environment-{index}-{mode}.stderr.log').write_bytes(errors)
                report = {'host_index':index, 'environment':mode, 'command_exit':code,
                          'stderr_bytes':len(errors), 'expected_revision':REVISION}
                try:
                    report['probe'] = json.loads(raw)
                except ValueError:
                    report['structured_output_missing'] = True
                # 返回已知运行库诊断的类别，不返回环境脚本的任意输出。
                text = errors.decode('utf-8', 'replace')
                report['stderr_categories'] = [phrase for phrase in (
                    'no version information available', 'error while loading shared libraries',
                    'symbol lookup error', 'command not found', 'Traceback') if phrase in text]
                print(json.dumps(report))
        finally:
            client.close()


if __name__ == '__main__':
    main()
