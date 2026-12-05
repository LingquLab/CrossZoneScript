import pathlib,json,subprocess,datetime,re,concurrent.futures
D=pathlib.Path(EVIDENCE)
def read(name):
 p=D/(name+'.json')
 if not p.exists():return dict(missing=True)
 x=json.loads(p.read_text());return dict(exit=x.get('exit'),stdout=x.get('stdout','')[:1400],stderr=x.get('stderr','')[:700])
result=dict(host=HOST,read_only=True,no_setdevice_no_kernel_no_reset=True,observed_UTC=datetime.datetime.now(datetime.timezone.utc).isoformat(),saved_examples={n:read(n) for n in ['proc-0-0','health-0-0','proc-15-0','health-15-0']})
def probe(i):
 row=dict(board=i)
 for kind in ['proc-mem','health']:
  p=subprocess.run(['npu-smi','info','-t',kind,'-i',str(i)],capture_output=True,text=True,timeout=15);row[kind]=dict(exit=p.returncode,stdout=p.stdout[:2200],stderr=p.stderr[:600])
 return row
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(probe,range(16)))
(D/'selector-without-chip-raw.json').write_text(json.dumps(rows,indent=2))
compact=[]
for row in rows:
 p=row['proc-mem'];h=row['health'];text=p['stdout']+' '+p['stderr'];state='unknown'
 if p['exit']==0 and not re.search(r'error|fail|invalid|not support',text,re.I):
  if re.search(r'Process id\s*:\s*\d+',text,re.I):state='busy'
  elif re.search(r'NPU ID\s*:\s*'+str(row['board'])+r'(?:\s|$)',text):state='idle'
 compact.append(dict(board=row['board'],state=state,proc_exit=p['exit'],health_exit=h['exit'],health_ok=h['exit']==0 and bool(re.search(r'Health Status\s*:\s*OK',h['stdout'])),error=(p['stderr'] or p['stdout'])[:160] if state=='unknown' else None))
result.update(selector_without_chip=compact,all_idle=all(x['state']=='idle' for x in compact),all_health_ok=all(x['health_ok'] for x in compact),evidence=str(D/'selector-without-chip-raw.json'))
(D/'selector-audit-result.json').write_text(json.dumps(result,indent=2));print(json.dumps(result,separators=(',',':')))
