import hashlib,json,pathlib,runpy,shlex,subprocess,sys
here=pathlib.Path(__file__).parent
payload=(here/'resources/build81-a3fa348-payload.tar.gz').read_bytes()
expected=json.loads((here/'resources/build81-a3fa348-payload-sha.json').read_text())['sha256']
assert hashlib.sha256(payload).hexdigest()==expected
helper=pathlib.Path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py')
assert helper.is_file()
h=runpy.run_path(str(helper))
pre=list(h['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('pr85-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-o','ServerAliveInterval=10']
code='PAYLOAD_SHA='+repr(expected)+chr(10)+(here/'build81_a3fa348_remote.py').read_text()
p=subprocess.run(pre+['root@90.90.93.81','/usr/bin/python3 -c '+shlex.quote(code)],input=payload,capture_output=True,timeout=1770)
pathlib.Path('pr85-build81-a3fa348.transport.log').write_bytes(p.stdout+p.stderr)
try:
    obj=json.loads(p.stdout.decode().splitlines()[-1]);pathlib.Path('pr85-build81-a3fa348-result.json').write_text(json.dumps(obj,indent=2));print(json.dumps(obj,separators=(',',':')))
except (ValueError,IndexError):
    print(json.dumps({'status':'TRANSPORT_FAILED','exit':p.returncode,'saved_log':'pr85-build81-a3fa348.transport.log','no_automatic_replay':True}))
sys.exit(p.returncode)
