"""Read saved af2a7aa probe-filter evidence; no replay or process signals."""
import json,pathlib,subprocess
from transport import find_ssh
sid='b563aca5-0ce4-4be7-b332-a335815c49c0'
expected='af2a7aabe9a99bc79d21cf40674427ece32c5c01'
here=pathlib.Path.cwd();anchors=[here]
for start in [here,pathlib.Path(__file__).resolve().parent]:
 for p in [start,*start.parents]:
  if p.name==sid and p not in anchors:anchors.append(p)
fallback=pathlib.Path(r'D:\code-project\harness\plugins\cross-zone-development\.state')/sid
if fallback.is_dir() and fallback not in anchors:anchors.append(fallback)
report=dict(read_only=True,device_launch=False,test_reexecuted=False,local=[])
names=['bs32-probe-filter-result.json','bs32-probe-filter-driver.stdout.log','direct-build-smoke.result.json']
seen=set()
for anchor in anchors:
 for name in names:
  candidates=[anchor/name];task=anchor/'runs'/'ep16-bs32-probe-filter-gate81'/'1'
  if task.is_dir():candidates.extend(task.rglob(name))
  for p in candidates:
   if not p.is_file() or str(p) in seen:continue
   seen.add(str(p))
   try:
    d=json.loads(p.read_text(errors='replace'))
    if d.get('revision')!=expected:continue
    item={k:d[k] for k in ('status','phase','stage','revision','root','device_launch') if k in d}
    if 'error' in d:item['error']=str(d['error'])[:240]
    report['local'].append(dict(file=p.name,result=item))
   except (ValueError,OSError):pass
code=(pathlib.Path(__file__).resolve().parent/'read_probe_filter_remote.py').read_text()
q=subprocess.run([*find_ssh('90.90.93.81'),'python3 -'],input=code,capture_output=True,text=True,timeout=70)
(pathlib.Path.cwd()/'probe-filter-diagnostic.saved-stderr.txt').write_text(q.stderr)
report['ssh_exit_code']=q.returncode
if q.returncode:
 report.update(query_status='SSH_QUERY_FAILED',stderr_tail=q.stderr[-500:])
else:
 try:report.update(query_status='OK',remote=json.loads(q.stdout))
 except ValueError:report.update(query_status='RESPONSE_NOT_JSON',stdout_tail=q.stdout[-300:])
text=json.dumps(report,ensure_ascii=True,separators=(',',':'));assert len(text.encode())<3200
print(text)
