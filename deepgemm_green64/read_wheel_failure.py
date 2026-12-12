"""只读提取第5轮wheel的编译、链接或打包首错。"""
import argparse
import json
from pathlib import Path

from session_ssh import SessionSSH


REMOTE = r'''
import hashlib
import json
from pathlib import Path
import re

root = Path('/share/c00996840/ai/DeepGEMM-Ascend/pr3-green64-20261212')
work = root / 'work'
log = work / 'logs/deepgemm-wheel.log'
sdk = work / 'TileXR/install/lib64/libtile-comm.so'
state = json.loads((work / 'build-state.json').read_text())
assert state['candidate'] == '2ff3f36a450a721cce0439cbf674c31a67ec8a6d'
assert state['stage'] == 'failed'
assert log.is_file() and log.stat().st_size
concrete = re.compile(
    r'\bfatal error:|\berror [A-Z]\d{4}:|:\d+(?::\d+)?:\s*error:|'
    r'\berror:\s*(?:cannot|could not|unknown|invalid|unrecognized|command not found)|'
    r'undefined reference to|undefined symbol:|cannot find -l|'
    r'No such file or directory|No space left on device|Read-only file system|'
    r'Permission denied|Operation not permitted|Killed signal|out of memory|'
    r'^\s*(?:[A-Za-z0-9_.]*(?:Error|Exception)|AssertionError):\s*',
    re.I)
summary = re.compile(r'^\s*(?:ERROR:\s*Failed building wheel|ERROR:\s*Failed to build|'
                     r'error:\s*subprocess-exited-with-error|error:\s*command .+ failed|'
                     r'RuntimeError:\s*Error compiling objects|subprocess\.CalledProcessError:)', re.I)
escape = re.compile(r'\x1b\[[0-9;]*[A-Za-z]')
diagnostics = []
seen = set()
compiler = ''
for idx, raw in enumerate(log.open(encoding='utf-8', errors='replace'), 1):
    line = escape.sub('', raw).strip()
    if not compiler and (' -c ' in line or ' -shared ' in line):
        tool = re.search(r'(?<!\S)([\w/.+\-]*(?:g\+\+|gcc|clang\+\+))(?=\s)', line)
        if tool:
            compiler = tool.group(1)
    if not concrete.search(line) or summary.search(line) or line in seen:
        continue
    seen.add(line)
    diagnostics.append(dict(line=idx, diagnostic=line[:820]))
    if len(diagnostics) == 8:
        break
transport = json.loads((root/'leader-container-readiness.json').read_text()).get('transport_devices', {})
print(json.dumps(dict(log=str(log), log_bytes=log.stat().st_size, compiler=compiler,
                      diagnostics=diagnostics, sdk_installed=sdk.is_file(),
                      sdk_sha256=hashlib.sha256(sdk.read_bytes()).hexdigest() if sdk.is_file() else None,
                      toolkit=state.get('selected_toolkit', {}).get('cann'),
                      compatibility_patches=state.get('compatibility_patches', []),
                      transport_devices=transport, npu_workloads_started=False)))
'''

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file', type=Path, required=True)
    args = parser.parse_args()
    with SessionSSH(args.args_file.parent/'ssh-logs') as ssh:
        result = ssh.run('7.248.102.57', REMOTE, 'read-wheel-failure', timeout=90)
    print(json.dumps(result))
