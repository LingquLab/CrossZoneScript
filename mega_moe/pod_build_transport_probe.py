#!/usr/bin/env python3
"""对比前台 SSH 与 Docker 通道存活；读取内存限制，不编译、不使用 NPU。"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import logging
from pathlib import Path
import shlex
import socket
import sys
import time

from pod_ep64_mte_read import connect_hosts
from pod_common import credentials


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', required=True, type=Path)
    options = json.loads(parser.parse_args().args_file.read_text())
    assert options in ({'duration_seconds': 70}, {'tcp_only': True})
    logging.disable(logging.CRITICAL)
    if options.get('tcp_only'):
        hosts, _, _ = credentials()
        def reachable(item):
            index, host = item
            started = time.monotonic()
            try:
                with socket.create_connection((host, 22), timeout=3):
                    return {'host_index':index,'ssh_port':'OPEN','elapsed_seconds':round(time.monotonic()-started,3)}
            except OSError as error:
                return {'host_index':index,'ssh_port':'UNREACHABLE','error_type':type(error).__name__,
                        'errno':error.errno,'elapsed_seconds':round(time.monotonic()-started,3)}
        with ThreadPoolExecutor(max_workers=8) as executor:
            rows=list(executor.map(reachable,enumerate(hosts)))
        print(json.dumps({'read_only':True,'tests_started':False,'authentication_attempted':False,'nodes':rows},separators=(',',':')),flush=True)
        return
    sys.path.insert(0, str(Path.cwd().parent / '9892bfb4-9139-485f-b1c8-82657febd9e8/urma-bench/ssh-deps'))
    pulse = r'''import json,time
started=time.monotonic()
while time.monotonic()-started<70:
 print(json.dumps({'heartbeat':True,'elapsed':round(time.monotonic()-started)}),flush=True)
 time.sleep(5)
print(json.dumps({'done':True,'elapsed':round(time.monotonic()-started)}),flush=True)
'''
    memory = r'''import json,pathlib
root=pathlib.Path('/sys/fs/cgroup')
report={}
for name in ('memory.max','memory.current','memory.events','memory/memory.limit_in_bytes','memory/memory.usage_in_bytes','memory/memory.oom_control'):
 p=root/name
 if p.is_file():report[name]=p.read_text().strip()
info={line.split(':')[0]:int(line.split()[1]) for line in pathlib.Path('/proc/meminfo').read_text().splitlines() if line.startswith(('MemTotal:','MemAvailable:'))}
report['host_memory_kib']=info
print(json.dumps(report,separators=(',',':')))
'''
    clients = {}
    try:
        client = connect_hosts(clients, (0,))[0]
        client.get_transport().set_keepalive(15)
        stdin, out, err = client.exec_command(shlex.join(['docker','exec','deepep_test','/usr/bin/python3','-c',memory]), timeout=20)
        stdin.close(); raw, errors = out.read(2000), err.read(1000)
        assert out.channel.recv_exit_status() == 0 and not errors
        report = {'read_only':True,'tests_started':False,'memory':json.loads(raw)}
        commands = {
            'host': ['python3','-c',pulse],
            'docker_interactive': ['docker','exec','-i','deepep_test','/usr/bin/python3','-c',pulse],
            'docker_noninteractive': ['docker','exec','deepep_test','/usr/bin/python3','-c',pulse],
        }
        def probe(item):
            name, argv = item
            started = time.monotonic()
            try:
                stdin, out, err = client.exec_command(shlex.join(argv), timeout=95)
                stdin.close();raw, errors=out.read(8000),err.read(1000)
                code=out.channel.recv_exit_status()
                records=[json.loads(line) for line in raw.decode().splitlines()]
                return {'name':name,'exit_code':code,'elapsed_seconds':round(time.monotonic()-started,2),
                        'heartbeat_count':sum(bool(row.get('heartbeat')) for row in records),
                        'last_elapsed_seconds':records[-1].get('elapsed') if records else None,
                        'done':bool(records and records[-1].get('done')),'stderr_bytes':len(errors)}
            except Exception as error:
                return {'name':name,'error_type':type(error).__name__,'elapsed_seconds':round(time.monotonic()-started,2)}
        with ThreadPoolExecutor(max_workers=3) as executor:
            report['channels']=list(executor.map(probe,commands.items()))
        report['transport_active_after']=bool(client.get_transport() and client.get_transport().is_active())
        text=json.dumps(report,separators=(',',':'));assert len(text.encode())<1800
        print(text,flush=True)
    finally:
        for client in clients.values():client.close()


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(json.dumps({'status':'FAIL','error_type':type(error).__name__,'read_only':True,'tests_started':False}))
        raise SystemExit(2)
