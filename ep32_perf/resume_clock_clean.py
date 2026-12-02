"""Retain only uncontended paired-seed results; retry affected variants serially."""
import contextlib,json,pathlib,sys,time
HERE=pathlib.Path(__file__).resolve().parent
BASE=pathlib.Path('D:/code-project/harness/plugins/cross-zone-development/.state/6473bca2-ed0c-42ed-84f2-fd3ded11f60b')

def main():
 sys.path.insert(0,str(HERE))
 import run_roce433_pair as template
 original=template.PREP
 source=(HERE/'run_clock_round1.py').read_text()
 ledger=BASE/'clock-clean-resume-v2-once.json'
 with ledger.open('x') as f:json.dump({'status':'CLAIMED'},f)
 seeds=[20261128,20261129,20261130,20261201,20261202];accepted=[];attempts=[]
 for index in range(1,6):
  p=BASE/('clock-round'+str(index)+'-summary.json')
  if p.exists():rows=json.loads(p.read_text())
  else:
   state=BASE/('clock-round'+str(index)+'-run-status.json')
   rows=[]
   if state.exists():
    for saved in json.loads(state.read_text()).get('results',[]):
     posts=json.loads((pathlib.Path(saved['archive'])/'post-results.json').read_text());cases=posts[0]['evidence'].get('results',[])
     rows.append({**saved,'comparison':cases[0].get('comparison',{}) if cases else {}})
  bylabel={r['label']:r for r in rows}
  for label in ['roce433','o3','fusion','latest']:
   current=bylabel.get(label,{'label':label,'status':'NOT_RUN','runtime_contended':None});seed=seeds[index-1]
   for attempt in range(0,9):
    if current['status']=='PASS' and current.get('runtime_contended') is False:break
    assert attempt<8,'Repeated contention; valid sample still missing'
    tag='clock-clean-v2-r'+str(index)+'-'+label+'-a'+str(attempt+1)
    template.PREP=original.replace("'--seed','20261128'","'--seed','"+str(seed)+"'")
    s=source.replace('clock-round1',tag).replace("'clock_aligned_round':1","'clock_aligned_round':"+str(index)).replace("'seed':20261128","'seed':"+str(seed))
    marker=' template.PREP=template.PREP.replace('
    at=s.index(marker);s=s[:at]+" specs.SPECS=[x for x in specs.SPECS if x[0]=="+repr(label)+"]\n"+s[at:]
    s=s.replace(" # Reuse the reversible MTU wrapper;", " source=source.replace(\"m['PRE'],HOSTS\", \"list(m['PRE'])+['-o','ServerAliveInterval=10','-o','ServerAliveCountMax=12'],HOSTS\")\n # Reuse the reversible MTU wrapper;")
    ns={'__name__':'clean_retry' ,'__file__':str(HERE/'run_clock_round1.py')}
    exec(compile(s,tag+'.py','exec'),ns)
    with (BASE/(tag+'-controller.log')).open('x',encoding='utf-8') as log:
     with contextlib.redirect_stdout(log):ns['main']()
    result=json.loads((BASE/(tag+'-summary.json')).read_text());assert len(result)==1;current=result[0]
    attempts.append({'round':index,'seed':seed,'label':label,'attempt':attempt+1,'status':current['status'],'runtime_contended':current.get('runtime_contended'),'tag':tag})
    ledger.write_text(json.dumps({'status':'RUNNING','accepted':accepted,'attempts':attempts}))
    print(json.dumps(attempts[-1]),flush=True)
   comparison=current.get('comparison') or {};assert comparison.get('seed')==seed
   assert comparison.get('per_iteration_device_alignment')=='tilexr-sleep-at-per-iteration-v1'
   accepted.append({'round':index,'seed':seed,**current})
   ledger.write_text(json.dumps({'status':'RUNNING','accepted':accepted,'attempts':attempts}))
 assert len(accepted)==20 and all(x['runtime_contended'] is False for x in accepted)
 (BASE/'clock-five-seeds-clean-results-v2.json').write_text(json.dumps(accepted))
 ledger.write_text(json.dumps({'status':'COMPLETED','accepted':accepted,'attempts':attempts}))
 print(json.dumps({'status':'COMPLETED','uncontended_results':20,'retries':len(attempts),'results':[{'seed':x['seed'],'label':x['label'],'performance':x['performance']} for x in accepted]}))

if __name__=='__main__':main()
