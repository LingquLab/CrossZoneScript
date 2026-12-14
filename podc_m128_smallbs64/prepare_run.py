"""Prepare m128 small-BS variants offline, reusing the existing source/Host build."""
import base64
import hashlib
import json
from pathlib import Path
import sys

import bundle
import config

sys.path.append(str(Path(__file__).parent.parent / 'podc_dataflag_compare'))
from transport import jump

WORK = Path('D:/7_server_check/crose-zone/podc-m128-smallbs64-948612e9')


def main():
    WORK.mkdir(parents=True, exist_ok=True)
    files = {name: dict(data=base64.b64encode(code.encode()).decode(), sha256=hashlib.sha256(code.encode()).hexdigest())
             for name, code in bundle.files().items()}
    code = '''import base64,hashlib,json,pathlib,subprocess
root=pathlib.Path(ROOT_VALUE);root.mkdir(parents=True,exist_ok=True)
assert not (root/'benchmark-state.json').exists(),'Inspect saved benchmark before replay'
for name,item in FILES_VALUE.items():
 data=base64.b64decode(item['data']);assert hashlib.sha256(data).hexdigest()==item['sha256'];p=root/name
 if not p.is_file() or hashlib.sha256(p.read_bytes()).hexdigest()!=item['sha256']:p.write_bytes(data)
p=subprocess.run(['python3','-B',str(root/'prepare_bastion.py')],capture_output=True,text=True,timeout=2600)
assert p.stdout.strip(),'No offline summary; inspect saved state: '+p.stderr[-1000:]
print(json.dumps(json.loads(p.stdout)))
'''.replace('ROOT_VALUE', repr(config.ROOT)).replace('FILES_VALUE', repr(files))
    result = jump(code, 2640)
    (WORK/'offline-state.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(json.dumps(result))
    return 0 if result.get('pass_') else 1


if __name__ == '__main__':
    raise SystemExit(main())
