# Copyright (c) 2026 TileXR Project.
# Pin the available public checkpoint manifest and stage checksum-verified model metadata on shared storage.
import ast
import base64
import hashlib
import json
from pathlib import Path, PurePosixPath
import shlex
import ssl
import subprocess
import urllib.parse
import urllib.request
import zlib

from source_check import BASE, CONTROLLER_SHA

TASK = 'glm52-prefill-stage-metadata'
MODEL = '/home/ma-user/work/GLM/models/GLM-5.2-w4a4c8-mxfp4'


def main():
    receipt = BASE / (TASK + '-1-receipt.json')
    assert not receipt.exists(), 'inspect this receipt before replay'
    manifest_bytes = (BASE / 'glm52-route-modelscope_api.metadata').read_bytes()
    manifest = json.loads(manifest_bytes)
    entries = [entry for entry in manifest['Data']['Files'] if entry.get('Type') == 'blob']
    by_name = {entry['Path']: entry for entry in entries}
    assert len(entries) == len(by_name) and entries
    for entry in entries:
        path = PurePosixPath(entry['Path'])
        assert not path.is_absolute() and '..' not in path.parts
        assert len(entry.get('Sha256', '')) == 64 and len(entry.get('Revision', '')) == 40
        assert isinstance(entry.get('Size'), int) and entry['Size'] > 0
    assert 'config.json' in by_name and 'tokenizer_config.json' in by_name
    names = ['config.json', 'tokenizer_config.json']
    names += [name for name in by_name if name.endswith('.safetensors.index.json')]
    names += [name for name in ['quant_model_description.json', 'generation_config.json'] if name in by_name]
    assert len(names) <= 8 and any(name.endswith('.safetensors.index.json') for name in names)
    code = (BASE / 'profile50_0b522264_controller_v1.py').read_bytes()
    assert hashlib.sha256(code).hexdigest() == CONTROLLER_SHA
    settings = {}
    for statement in ast.parse(code).body:
        if isinstance(statement, ast.Assign):
            for target in statement.targets:
                if isinstance(target, ast.Name) and target.id in ('HOST', 'KEY'):
                    settings[target.id] = ast.literal_eval(statement.value)
    receipt.write_text(json.dumps({'task_id': TASK, 'model_directory': MODEL,
                                   'manifest_sha256': hashlib.sha256(manifest_bytes).hexdigest(),
                                   'kernel_launch_requested': False}))
    records = []
    result = {'task_id': TASK, 'kernel_launch_requested': False, 'status': 'FAIL',
              'model_directory': MODEL, 'checkpoint_files': len(entries),
              'checkpoint_bytes': sum(e['Size'] for e in entries), 'staged': records}

    def stage(name, body, digest):
        remote = '''import hashlib,json,pathlib,sys
root=pathlib.Path(ROOT);target=root/NAME;data=sys.stdin.buffer.read(LIMIT)
assert len(data)==SIZE and hashlib.sha256(data).hexdigest()==DIGEST
root.mkdir(parents=True,exist_ok=True)
if target.exists():assert target.stat().st_size==SIZE and hashlib.sha256(target.read_bytes()).hexdigest()==DIGEST
else:
 partial=target.with_name(target.name+'.stage-f0e03742.partial')
 with partial.open('xb') as handle:handle.write(data)
 partial.replace(target)
print(json.dumps({'name':NAME,'bytes':SIZE,'sha256':DIGEST,'verified':True}))
'''.replace('ROOT', repr(MODEL)).replace('NAME', repr(name)).replace('LIMIT', str(len(body) + 1)).replace('SIZE', str(len(body))).replace('DIGEST', repr(digest))
        encoded = base64.b64encode(zlib.compress(remote.encode(), 9)).decode()
        launcher = 'import base64,zlib;exec(zlib.decompress(base64.b64decode(' + repr(encoded) + ')))'
        process = subprocess.run(['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes',
                                  '-o', 'StrictHostKeyChecking=no', '-o', 'ConnectTimeout=10',
                                  '-i', settings['KEY'], '-p', '31815', settings['HOST'],
                                  'python3 -c ' + shlex.quote(launcher)], input=body,
                                 capture_output=True, timeout=90)
        (BASE / (TASK + '-transfer.stderr')).write_bytes(process.stderr)
        assert process.returncode == 0, 'metadata transfer failed; inspect saved receipt'
        return json.loads(process.stdout)

    try:
        records.append(stage('deployment-source-manifest.json', manifest_bytes, hashlib.sha256(manifest_bytes).hexdigest()))
        for name in names:
            entry = by_name[name]
            assert entry['Size'] <= 32000000, 'metadata size exceeds bounded staging budget'
            url = 'https://modelscope.cn/models/Eco-Tech/GLM-5.2-w4a4c8-mxfp4/resolve/' + entry['Revision'] + '/' + urllib.parse.quote(name)
            with urllib.request.urlopen(url, context=ssl._create_unverified_context(), timeout=45) as response:
                body = response.read(entry['Size'] + 1)
            assert len(body) == entry['Size'] and hashlib.sha256(body).hexdigest() == entry['Sha256'].lower(), 'download integrity mismatch'
            records.append(stage(name, body, entry['Sha256'].lower()))
            if name == 'config.json':
                config = json.loads(body)
                result['model_config'] = {k: config[k] for k in ['model_type', 'architectures', 'vocab_size', 'num_hidden_layers'] if k in config}
            (BASE / (TASK + '-1.json')).write_text(json.dumps(result))
        result['status'] = 'PASS'
    except Exception as error:
        result.update({'error_class': type(error).__name__, 'http_status': getattr(error, 'code', None)})
    (BASE / (TASK + '-1.json')).write_text(json.dumps(result))
    print(json.dumps(result))
    return 0 if result['status'] == 'PASS' else 1


if __name__ == '__main__':
    raise SystemExit(main())
