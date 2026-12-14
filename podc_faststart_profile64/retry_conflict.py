"""Create a no-Git bootstrap for a verified, bounded resource-conflict resume."""
import hashlib
from pathlib import Path

import config
import runtime_bundle


def server_source():
    hashes = {name:hashlib.sha256(code.encode()).hexdigest() for name,code in runtime_bundle.files().items()}
    return (Path(__file__).parent/'retry_conflict_server.py').read_text().replace(
        'ASSET_VALUE', repr(config.ROOT)).replace('COMMITS_VALUE', repr(config.COMMITS)).replace('HASHES_VALUE', repr(hashes))


def client_source():
    return '''import json,pathlib,shutil,subprocess
candidate=pathlib.Path('C:/Windows/System32/OpenSSH/ssh.exe')
p=subprocess.run([str(candidate) if candidate.is_file() else shutil.which('ssh'),'-T','-o','BatchMode=yes','-o','ConnectTimeout=8','-o','ServerAliveInterval=15','-o','ServerAliveCountMax=3','-p','8120','root@7.221.134.132','python3 -B -'],input=SERVER_VALUE,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=4850)
assert p.returncode==0,p.stderr[-1400:]
result=json.loads(p.stdout);work=pathlib.Path('D:/7_server_check/crose-zone/podc-faststart-a627e73-profile64-948612e9')
(work/'bs1024-conflict-retry-state.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
payload=json.dumps(result);assert len(payload.encode())<60000
print(payload);raise SystemExit(0 if result.get('pass_') else 1)
'''.replace('SERVER_VALUE', repr(server_source()))


if __name__ == '__main__':
    exec(compile(client_source(), '<bounded-conflict-resume>', 'exec'), {})
