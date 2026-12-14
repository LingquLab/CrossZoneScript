"""Pin latest fast-start source on green PC; build/deploy with no NPU allocation."""
import base64
import hashlib
import json
from pathlib import Path
import shlex
import sys

import bundle
import config

sys.path.append(str(Path(__file__).parent.parent / 'podc_dataflag_compare'))
import source_archive
from transport import jump, run, ssh_program

WORK = Path('D:/7_server_check/crose-zone/podc-faststart-a627e73-profile64-948612e9')


def main():
    WORK.mkdir(parents=True, exist_ok=True)
    source_archive.WORK = WORK
    state = dict(stage='source_fetch', pass_=False, commits=config.COMMITS,
                 world=64, npu_initialized=False, resources_reserved=False)
    try:
        archive = source_archive.source_archive('faststart', config.COMMITS['faststart'])
        files = {name: dict(data=base64.b64encode(code.encode()).decode(), sha256=hashlib.sha256(code.encode()).hexdigest())
                 for name, code in bundle.files().items()}
        state['stage'] = 'script_deployment'
        code = '''import base64,hashlib,pathlib,json
root=pathlib.Path(ROOT_VALUE);root.mkdir(parents=True,exist_ok=True)
assert not (root/'benchmark-state.json').exists(),'Existing benchmark requires saved-state inspection'
for name,item in FILES_VALUE.items():
 data=base64.b64decode(item['data']);assert hashlib.sha256(data).hexdigest()==item['sha256'];p=root/name
 if not p.is_file() or hashlib.sha256(p.read_bytes()).hexdigest()!=item['sha256']:p.write_bytes(data)
print(json.dumps(dict(pass_=True)))
'''.replace('ROOT_VALUE', repr(config.ROOT)).replace('FILES_VALUE', repr(files))
        assert jump(code, 40)['pass_']
        state['stage'] = 'source_deployment'
        data = archive.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        target = config.ROOT + '/faststart-source.tar.gz'
        code = 'import pathlib,sys,hashlib,json\np=pathlib.Path(' + repr(target) + ');data=sys.stdin.buffer.read();assert hashlib.sha256(data).hexdigest()==' + repr(digest) + '\nif not p.is_file() or hashlib.sha256(p.read_bytes()).hexdigest()!=' + repr(digest) + ':p.write_bytes(data)\nprint(json.dumps(dict(pass_=True)))'
        raw = run([ssh_program(), '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8', '-p', '8120',
                   'root@7.221.134.132', 'python3 -B -c ' + shlex.quote(code)], 120, input=data)
        assert json.loads(raw)['pass_']
        state['stage'] = 'offline_build_and_deployment'
        code = 'import subprocess,json\np=subprocess.run(["python3","-B",' + repr(config.ROOT + '/prepare_bastion.py') + '],capture_output=True,text=True,timeout=4200)\nassert p.stdout.strip(),"No offline summary: "+p.stderr[-1200:]\nprint(json.dumps(json.loads(p.stdout)))'
        state = jump(code, 4240)
    except Exception as exc:
        state.update(error_type=type(exc).__name__, error=str(exc)[-2000:])
    (WORK / 'offline-state.json').write_text(json.dumps(state, indent=2), encoding='utf-8')
    print(json.dumps(state))
    return 0 if state.get('pass_') else 1


if __name__ == '__main__':
    raise SystemExit(main())
