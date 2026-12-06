import pathlib,runpy,subprocess,json,hashlib
h=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py')
pre=list(h['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10']
code=(pathlib.Path(__file__).parent/'expert_major_saved_wait_read_remote.py').read_text()
r=subprocess.run(pre+['root@90.90.93.79','/usr/bin/python3 -'],input=code,capture_output=True,text=True,timeout=100)
pathlib.Path('expert-major-saved-wait-read.transport.log').write_text(r.stdout+r.stderr)
assert r.returncode==0,'Saved wait read failed; no replay'
v=json.loads(r.stdout.splitlines()[-1]);full=pathlib.Path('expert-major-saved-wait-full.json');full.write_text(json.dumps(v,indent=2))
o={k:v[k] for k in v if k!='groups'};o.update(full_report=str(full.resolve()),full_report_sha256=hashlib.sha256(full.read_bytes()).hexdigest(),groups=[])
for g in v['groups']:
 a={k:g[k] for k in g if k not in ['ranks','models']};a['ranks']=[]
 for x in g['ranks']:
  row={k:x[k] for k in x if k not in ['samples','path','sha256']}
  if x.get('rank')==0:row.update({k:x[k] for k in ['samples','path','sha256'] if k in x})
  a['ranks'].append(row)
 a['models']=[]
 for m in g.get('models',[]):
  ms=m['per_rank'];a['models'].append({'phase':m['phase'],'replay_id':m['replay_id'],'model_count':len(ms),'all_validated':all(x['residual_validated'] is True for x in ms),'all_resolved':all(x['rate_resolved'] is True for x in ms),'any_clamped':any(x['rate_clamped'] is not False for x in ms)})
 o['groups'].append(a)
s=json.dumps(o,separators=(',',':'));pathlib.Path('expert-major-saved-wait-compact.json').write_text(s);assert len(s.encode())<26000,'Compact output exceeds guard';print(s)
