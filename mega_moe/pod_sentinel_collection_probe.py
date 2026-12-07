#!/usr/bin/env python3
"""只读检查已保存的 SCP 错误与部署器传输入口，不启动测试。"""
import argparse
import json
import logging
from pathlib import Path
import shlex
import sys

from pod_ep64_mte_read import connect_hosts


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', required=True, type=Path)
    assert json.loads(parser.parse_args().args_file.read_text()) == {'inspect': 'saved_collection'}
    logging.disable(logging.CRITICAL)
    old = Path.cwd().parent / '9892bfb4-9139-485f-b1c8-82657febd9e8'
    sys.path.insert(0, str(old / 'urma-bench/ssh-deps'))
    source = r'''import ast,json,pathlib,re,shutil
root=pathlib.Path('/deepep-test/megamoe-ep64-results/codex-ceab9981-sentinel-deadline/segment-collect_saved-deadline-recover-1')
report={'read_only':True,'tests_started':False}
log=root/'collect-node01.log'
lines=log.read_text(errors='replace').splitlines()
report['scp_error']=[line[:240] for line in lines[:5] if not re.search(r'password|token|secret',line,re.I)]
wrapper=pathlib.Path('/opt/deepgemm-ep64/bin/python3').read_text()
report['wrapper_transport_setup']=[line.strip()[:240] for line in wrapper.splitlines() if any(word in line for word in ('os.environ','os.execv','PATH','ssh_config')) and not re.search(r'password|token|secret',line,re.I)][:6]
report['transport_bins']={name:shutil.which(name) for name in ('ssh','scp')}
report['installed_bins']=[p.name for p in pathlib.Path('/opt/deepgemm-ep64/bin').iterdir() if any(word in p.name for word in ('ssh','scp','controller'))]
text=json.dumps(report,separators=(',',':'));assert len(text.encode())<1800;print(text)
'''
    clients = {}
    try:
        client = connect_hosts(clients, (0,))[0]
        stdin, out, err = client.exec_command(shlex.join([
            'timeout', '-k', '3', '30', 'docker', 'exec', 'deepep_test', '/usr/bin/python3', '-c', source]), timeout=40)
        stdin.close()
        raw, errors = out.read(1801), err.read(1001)
        assert out.channel.recv_exit_status() == 0 and not errors and len(raw) <= 1800
        print(json.dumps(json.loads(raw), separators=(',', ':')), flush=True)
    finally:
        for client in clients.values():
            client.close()


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print(json.dumps({'inspection': 'FAIL', 'error_type': type(exc).__name__, 'tests_started': False}))
        raise SystemExit(2)
