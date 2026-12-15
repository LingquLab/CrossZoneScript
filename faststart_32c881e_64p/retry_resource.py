"""Bastion-only recovery; do not change any deployed worker, artifact or lock."""
import base64
import hashlib
import json
import common
import run


def source():
    code=(common.HERE/'retry_resource_server.py').read_bytes()
    return r'''import base64,hashlib,json,pathlib,subprocess
root=pathlib.Path(ROOT_VALUE);data=base64.b64decode(CODE_VALUE)
assert hashlib.sha256(data).hexdigest()==DIGEST_VALUE
assert not (root/'resource-retry-once.json').exists(),'Resource recovery already accepted; inspect rather than replay'
path=root/'runtime/retry_resource_server.py';path.write_bytes(data)
p=subprocess.run(['python3','-B',str(path)],capture_output=True,text=True,timeout=6600)
assert p.stdout.strip(),'Recovery did not produce summary; inspect saved state: '+p.stderr[-1800:]
result=json.loads(p.stdout);assert (p.returncode==0)==bool(result['pass_'])
print(json.dumps(result))
'''.replace('ROOT_VALUE',repr(common.ROOT)).replace('CODE_VALUE',repr(base64.b64encode(code).decode())).replace('DIGEST_VALUE',repr(hashlib.sha256(code).hexdigest()))


if __name__=='__main__':
    previous=common.WORK/'benchmark-result.json'
    if previous.is_file():
        old=json.loads(previous.read_text(encoding='utf-8'))
        common.save('benchmark-result-before-resource-retry.json',old)
    result=common.jump(source(),6650)
    common.save('benchmark-result.json',result)
    result['raw_data_retention']='Server-side originals; only Rank0 profiling may be sent separately.'
    common.save('benchmark-result.json',result);print(json.dumps(result))
    raise SystemExit(0 if result['pass_'] else 1)
