"""Read saved green-local failures without reconnecting to hardware."""
import json
from settings import load_request, evidence_dir
args, config = load_request()
e = evidence_dir(config)
rows=[]
for path in sorted(e.glob('health-*.err')):
    text=path.read_text(errors='replace')
    if text.strip(): rows.append(dict(file=path.name,tail=text[-1800:]))
print(json.dumps(dict(errors=rows)))

health=e/'health.json'
if health.exists():
    data=json.loads(health.read_text())
    print(json.dumps(dict(health=[dict(hostname=d['hostname'],health=d['health'],interfaces=[dict(name=n['ifname'],addresses=[dict(ip=a['local'],prefixlen=a['prefixlen']) for a in n.get('addr_info',[])]) for n in d['interfaces']]) for d in data])))
