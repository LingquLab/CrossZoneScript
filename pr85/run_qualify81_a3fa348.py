import json,pathlib,runpy,shlex,subprocess,sys
here=pathlib.Path(__file__).parent
helper=pathlib.Path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py');assert helper.is_file()
h=runpy.run_path(str(helper))
pre=list(h['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('pr85-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-o','ServerAliveInterval=10']
code='TEST_WRAPPER='+repr((here/'tests/run_group4_bs32.py').read_text())+chr(10)+(here/'qualify81_a3fa348_remote.py').read_text()
p=subprocess.run(pre+['root@90.90.93.81','/usr/bin/python3 -'],input=code,capture_output=True,text=True,timeout=1100)
pathlib.Path('pr85-qualify81-a3fa348.transport.log').write_text(p.stdout+p.stderr)
try:
 obj=json.loads(p.stdout.splitlines()[-1]);pathlib.Path('pr85-qualify81-a3fa348-result.json').write_text(json.dumps(obj,indent=2));print(json.dumps(obj,separators=(',',':')))
except (ValueError,IndexError):print(json.dumps({'status':'TRANSPORT_FAILED','exit':p.returncode,'no_replay':True}))
sys.exit(p.returncode)
