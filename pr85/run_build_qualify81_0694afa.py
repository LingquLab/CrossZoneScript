import hashlib,json,pathlib,runpy,subprocess,sys
here=pathlib.Path(__file__).parent
payload=(here/'resources/build-qualify81-0694afa.tar.gz').read_bytes()
expected=json.loads((here/'resources/build-qualify81-0694afa-sha.json').read_text())['sha256']
assert hashlib.sha256(payload).hexdigest()==expected
helper=pathlib.Path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py');assert helper.is_file()
h=runpy.run_path(str(helper))
# Pass code and binary payload over stdin; no nested command quoting.
import base64
code='PAYLOAD_SHA='+repr(expected)+chr(10)+(here/'build_qualify81_0694afa_remote.py').read_text()
bootstrap='import sys,base64,io; code=base64.b64decode('+repr(base64.b64encode(code.encode()).decode())+'); payload=base64.b64decode('+repr(base64.b64encode(payload).decode())+'); sys.stdin=io.TextIOWrapper(io.BytesIO(payload)); exec(compile(code,"pr85-build-qualify-0694afa","exec"))'
p=subprocess.run(list(h['PRE'])+['-o','ConnectTimeout=10','-o','ServerAliveInterval=10','root@90.90.93.81','/usr/bin/python3 -'],input=bootstrap.encode(),capture_output=True,timeout=2700)
pathlib.Path('pr85-build-qualify81-0694afa.transport.log').write_bytes(p.stdout+p.stderr)
objects=[]
for line in p.stdout.decode(errors='replace').splitlines():
 try:objects.append(json.loads(line))
 except ValueError:pass
result={'exit':p.returncode,'build':objects[0] if objects else None,'qualification':objects[-1] if len(objects)>1 else None,'no_automatic_replay':True}
pathlib.Path('pr85-build-qualify81-0694afa-result.json').write_text(json.dumps(result,indent=2));print(json.dumps(result,separators=(',',':')))
sys.exit(p.returncode)
