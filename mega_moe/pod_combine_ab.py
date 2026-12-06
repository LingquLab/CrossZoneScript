#!/usr/bin/env python3
"""使用既有绿色端凭据，在指定容器准备或分段执行固定版本 EP64 A/B。"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import logging
from pathlib import Path
import shlex
import sys

from pod_common import credentials, connect
from pod_ep64_mte_read import connect_hosts
from pod_ep64_read import check_idle


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', required=True, type=Path)
    options = json.loads(parser.parse_args().args_file.read_text())
    assert options['action'] in ('prepare', 'run')
    assert options['container'] == 'deepep_test'
    logging.disable(logging.CRITICAL)
    old = Path.cwd().parent / '9892bfb4-9139-485f-b1c8-82657febd9e8'
    sys.path.insert(0, str(old / 'urma-bench/ssh-deps'))
    hosts, _, _ = credentials()
    assert hosts.index(options.pop('controller')) == 0
    # 预检已确认本任务控制机在既有清单中的索引为零。
    timeout = 1400 if options['action'] == 'prepare' else 850
    source = Path(__file__).with_name('container_combine_ab.py').read_text()
    key = options['action'] + '-' + options['segment']
    assert key.replace('-', '').replace('_', '').isalnum() and len(key) < 70
    root = Path.cwd() / 'urma-bench/combine-ab' / key
    root.mkdir(parents=True, exist_ok=False)
    if options['action'] == 'run':
        connected = {}
        try:
            peers = connect_hosts(connected)
            check_idle(peers, wait_seconds=120)
        finally:
            for peer in connected.values():
                peer.close()
    remote = '/tmp/mega-moe-ceab9981-combine-ab/' + key
    with connect(0) as client:
        with client.open_sftp() as sftp:
            try:
                sftp.mkdir(remote)
            except OSError:
                raise RuntimeError('REMOTE_SEGMENT_ALREADY_EXISTS_INSPECT_FIRST') from None
            with sftp.file(remote + '/container.py', 'w') as stream:
                stream.write(source)
            with sftp.file(remote + '/options.json', 'w') as stream:
                stream.write(json.dumps(options))
        # 脚本与参数仅通过 stdin 交给容器，避免依赖宿主机与容器共享源码路径。
        dispatch = r'''import json,pathlib,subprocess,sys
root=pathlib.Path(sys.argv[1]); container=sys.argv[2]; limit=int(sys.argv[3])
source=(root/'container.py').read_text(); options=(root/'options.json').read_text()
with (root/'stdout.json').open('wb') as out,(root/'stderr.log').open('wb') as err:
 p=subprocess.run(['docker','exec','-i',container,'/usr/bin/python3','-c',source,options],stdout=out,stderr=err,timeout=limit)
raw=(root/'stdout.json').read_bytes(); errors=(root/'stderr.log').read_bytes()
assert len(raw)<=56000 and not errors, 'CONTAINER_OUTPUT_REQUIRES_READ_ONLY_RECOVERY'
report=json.loads(raw); print(json.dumps(report)); sys.exit(p.returncode)
'''
        command = shlex.join(['python3', '-c', dispatch, remote, options['container'], str(timeout)])
        stdin, out, err = client.exec_command(command, timeout=timeout + 30)
        stdin.close()
        raw, errors = out.read(58001), err.read(4097)
        code = out.channel.recv_exit_status()
        (root / 'stdout.json').write_bytes(raw)
        (root / 'stderr.log').write_bytes(errors)
        assert len(raw) <= 58000 and not errors
        report = json.loads(raw)
        if options['action'] == 'run':
            # 宿主机 PID 命名空间中检查本次快照的所有 Python worker，包含 spawn 子进程。
            probe = r'''import json,os,pathlib,sys
pins=set(sys.argv[1:]); count=0
for p in pathlib.Path('/proc').iterdir():
 if not p.name.isdecimal() or int(p.name)==os.getpid(): continue
 try:
  cwd=os.readlink(p/'cwd'); command=(p/'comm').read_text().strip()
  if command.startswith('python') and any(pin in cwd for pin in pins): count+=1
 except (FileNotFoundError,ProcessLookupError,PermissionError,OSError): pass
print(json.dumps({'owned':count}))
'''
            pins = ['c69b0dae5f113b6dceb33c0649cac13241c26c5d',
                    '60b8da516b20af9a5952b130388139db811316fe']
            connected = {}
            try:
                clients = connect_hosts(connected)
                def check(client):
                    stdin, stdout, stderr = client.exec_command(
                        shlex.join(['python3', '-c', probe, *pins]), timeout=20)
                    stdin.close()
                    raw, errors = stdout.read(1024), stderr.read(1024)
                    assert stdout.channel.recv_exit_status() == 0 and not errors
                    return json.loads(raw)['owned']
                with ThreadPoolExecutor(max_workers=8) as pool:
                    release = list(pool.map(check, clients))
                report['owned_python_workers_after_segment'] = release
                (root / 'release.json').write_text(json.dumps(release))
                if release != [0] * 8:
                    report['status'] = 'FAIL'
                    report['failure_stage'] = 'verify_release'
                    code = 2
            finally:
                for peer in connected.values():
                    peer.close()
        print(json.dumps(report, allow_nan=False), flush=True)
        return code


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps({'status': 'FAIL', 'error_type': type(exc).__name__,
                          'inspect_saved_segment_before_retry': True}))
        raise SystemExit(2)
