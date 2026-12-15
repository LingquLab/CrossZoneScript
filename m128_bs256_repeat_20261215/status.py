"""Read saved single-case state and own processes without relaunching tests."""
import json
import common

SOURCE = r'''from datetime import datetime,timezone
import json,pathlib
root=pathlib.Path(ROOT_VALUE);state={}
for name in ['offline-state.json','once.json','benchmark-state.json']:
 p=root/name
 if p.is_file():state[name]=json.loads(p.read_text())
active=[]
for p in pathlib.Path('/proc').iterdir():
 if not p.name.isdecimal():continue
 try:
  args=(p/'cmdline').read_bytes().decode(errors='replace').split(chr(0))
  if str(root/'runtime/repeat_server.py') in args:active.append(int(p.name))
 except OSError:pass
s=state.get('benchmark-state.json',{});a=s.get('active_case',{})
result=dict(read_only=True,test_relaunched=False,device_status_queried=False,
 observed_at_utc=datetime.now(timezone.utc).isoformat(),active_controllers=active,
 stage=s.get('stage'),pass_=s.get('pass_'),selected_hosts=s.get('selected_hosts'),
 cases=s.get('cases'),active_case=a,offline_pass=state.get('offline-state.json',{}).get('pass_'))
print(json.dumps(result))
'''

if __name__ == '__main__':
    result = common.jump(SOURCE.replace('ROOT_VALUE', repr(common.ROOT)), 30)
    common.save('inspection.json', result)
    print(json.dumps(result))
