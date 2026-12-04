import pathlib,json,datetime
R=pathlib.Path('/root/deepep-build-validation/ep16-bs32-three-version-host79-v1');p=R/'comparison-state.json';now=datetime.datetime.now(datetime.timezone.utc).isoformat()
if not p.exists():
 print(json.dumps({'sample_UTC':now,'status':'NOT_STARTED_OR_NO_SAVED_STATE','root':str(R),'completed':0,'total':9,'no_interruption_or_launch':True},separators=(',',':')));raise SystemExit(0)
s=json.loads(p.read_text());rows=[];current=None;latest=None
for x in s.get('runs',[]):
 d=pathlib.Path(x['root']);f=d/'dispatch-state.json';inner=json.loads(f.read_text()) if f.exists() else {};r=inner.get('runs',[{}])[-1];status=r.get('status',x['status']);stats=r.get('statistics') or x.get('statistics') or {};row={'round':x['round']+1,'stage':x['stage'],'status':status}
 if status=='PASS':row.update(mean_us=stats.get('mean_us'),p99_us=stats.get('p99_us'),slowest_rank_mean_us=stats.get('slowest_rank_mean_us'))
 else:
  row.update(exit=r.get('exit'),error=r.get('error'));current={'round':row['round'],'stage':row['stage'],'status':status,'root':str(d)}
 rows.append(row)
 for name in ['BS32/process.stdout','BS32/process.stderr','dispatch-state.json','transport.stdout','route-identity.stderr']:
  f=d/name
  if f.is_file():
   t=f.stat().st_mtime
   if latest is None or t>latest['mtime']:latest={'path':str(f),'mtime':t,'UTC':datetime.datetime.fromtimestamp(t,datetime.timezone.utc).isoformat(),'bytes':f.stat().st_size}
o={'sample_UTC':now,'status':s.get('status'),'completed':sum(x['status']=='PASS' for x in rows),'total':9,'current':current,'latest_log':latest,'rows':rows,'root':str(R),'error':s.get('error'),'no_interruption_or_launch':True}
if s.get('status')=='PASS':
 o['across_batch']=s.get('across_batch');o['deltas']=s.get('deltas')
(R/'latest-readonly-status.json').write_text(json.dumps(o,indent=2));text=json.dumps(o,separators=(',',':'))
if len(text.encode())>3700:
 o.pop('across_batch',None);o.pop('deltas',None);o['full_summary']=str(R/'comparison-state.json');text=json.dumps(o,separators=(',',':'))
assert len(text.encode())<3900;print(text)
