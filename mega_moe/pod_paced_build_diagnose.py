"""只读提取固定 paced 构建的报告解析问题和首批编译错误，不运行构建或 NPU。"""
import argparse
import json
import logging
from pathlib import Path
import re
import shlex
import sys
from pod_ep64_mte_read import connect_hosts


def signals(raw):
    lines = raw.decode('utf-8', errors='replace').splitlines()
    return [line[:500] for line in lines if re.search(
        r'\b\w*(?:Error|Exception):|error:|fatal error:|CMake Error|No such file|Permission denied|Killed|timed out|No space left', line)][:6]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    options = json.loads(parser.parse_args().args_file.read_text())
    revision = options['revision']
    assert re.fullmatch(r'[0-9a-f]{40}', revision)
    root = Path.cwd() / 'urma-bench' / revision / 'pod-paced-build'
    result = {'revision': revision, 'local': {}, 'remote': {}}
    for name in ('host0-build.stdout.json', 'host0-build.stderr.log'):
        path = root / name
        if path.is_file():
            raw = path.read_bytes()
            row = {'bytes': len(raw), 'signals': signals(raw)}
            records = []
            for line in raw.decode('utf-8', errors='replace').splitlines():
                try:
                    value = json.loads(line)
                except ValueError:
                    continue
                if isinstance(value, dict):
                    records.append({k: value[k] for k in ('revision', 'tree', 'status', 'first_failure_stage', 'error_type', 'builds', 'failure_excerpt') if k in value})
            row['json_records'] = records[:3]
            result['local'][name] = row
    old = Path.cwd().parent / '9892bfb4-9139-485f-b1c8-82657febd9e8'
    sys.path.insert(0, str(old / 'urma-bench/ssh-deps'))
    logging.disable(logging.CRITICAL)
    connected = {}
    remote = '/tmp/mega-moe-ceab9981-paced-build-' + revision[:8]
    try:
        client = connect_hosts(connected, (4,))[0]
        probe = """import json,os,subprocess,sys
root=sys.argv[1]
rows=[]
for line in subprocess.check_output(['ps','-eo','pid=,ppid=,etimes=,comm=,args='],text=True).splitlines():
 fields=line.split(None,4)
 if len(fields)!=5: continue
 pid,ppid,seconds,comm,args=fields
 if int(pid)==os.getpid() or root not in args: continue
 if comm not in ('python3','python','timeout','cmake','bisheng','c++','g++','cc1plus'): continue
 rows.append({'pid':int(pid),'ppid':int(ppid),'elapsed_seconds':int(seconds),'program':comm})
print(json.dumps({'owned_build_processes':rows}))
"""
        stdin, stdout, stderr = client.exec_command(shlex.join(['python3', '-c', probe, remote]), timeout=30)
        stdin.close()
        raw, errors = stdout.read(16384), stderr.read(4096)
        result['process_query_exit'] = stdout.channel.recv_exit_status()
        result['process_query_errors'] = signals(errors)
        if raw:
            result.update(json.loads(raw))
        with client.open_sftp() as sftp:
            sftp.get_channel().settimeout(30)
            for name in ('source-manifest.json', 'build-summary.json', 'build-logs/off-configure.log',
                         'build-logs/off-build.log', 'build-logs/off-install.log',
                         'build-logs/off-sgl-configure.log', 'build-logs/off-sgl-build.log'):
                try:
                    size = sftp.stat(remote + '/' + name).st_size
                    with sftp.open(remote + '/' + name, 'rb') as stream:
                        raw = stream.read(min(size, 131072))
                except FileNotFoundError:
                    result['remote'][name] = {'exists': False}
                    continue
                row = {'exists': True, 'bytes': size, 'signals': signals(raw)}
                if name == 'build-logs/off-sgl-configure.log':
                    row['configuration_tail'] = [line[:400] for line in raw.decode('utf-8', errors='replace').splitlines()[-12:]]
                if name.endswith('.json'):
                    try:
                        value = json.loads(raw)
                        row['report'] = {k: value[k] for k in ('revision', 'tree', 'status', 'first_failure_stage', 'error_type', 'builds', 'failure_excerpt') if k in value}
                    except ValueError:
                        row['json_valid'] = False
                result['remote'][name] = row
        print(json.dumps(result, allow_nan=False), flush=True)
        return 0
    finally:
        for client in connected.values():
            client.close()


if __name__ == '__main__':
    raise SystemExit(main())
