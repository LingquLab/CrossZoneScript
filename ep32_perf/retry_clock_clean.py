"""Retain only uncontended paired-seed results; retry affected variants serially."""
import contextlib,json,pathlib,sys,time
HERE=pathlib.Path(__file__).resolve().parent
BASE=pathlib.Path('D:/code-project/harness/plugins/cross-zone-development/.state/6473bca2-ed0c-42ed-84f2-fd3ded11f60b')

def main():
 sys.path.insert(0,str(HERE))
 deadline=time.monotonic()+21600
 while True:
  paths=[BASE/('clock-round'+str(i)+'-summary.json') for i in range(1,6)]
  if all(p.exists() for p in paths):break
  assert time.monotonic()<deadline,'Original series incomplete; do not overlap device work'
  time.sleep(30)
 import run_roce433_pair as template
 original=template.PREP
 source=(HERE/'run_clock_round1.py').read_text()
 ledger=BASE/'clock-clean-retries-once.json'
 with ledger.open('x') as f:json.dump({'status':'CLAIMED'},f)
 seeds=[20261128,20261129,20261130,20261201,20261202];accepted=[];attempts=[]
 for index,p in enumerate(paths,1):
  rows=json.loads(p.read_text())
  for row in rows:
   label=row['label'];current=row;seed=seeds[index-1]
   for attempt in range(0,9):
    if current['status']=='PASS' and current.get('runtime_contended') is False:break
    assert attempt<8,'Repeated contention; valid sample still missing'
    tag='clock-clean-r'+str(index)+'-'+label+'-a'+str(attempt+1)
    template.PREP=original.replace("'--seed','20261128'","'--seed','"+str(seed)+"'")
    s=source.replace('clock-round1',tag).replace("'clock_aligned_round':1","'clock_aligned_round':"+str(index)).replace("'seed':20261128","'seed':"+str(seed))
    marker=' template.PREP=template.PREP.replace('
    at=s.index(marker);s=s[:at]+" specs.SPECS=[x for x in specs.SPECS if x[0]=="+repr(label)+"]\n"+s[at:]
    ns={'__name__':'clean_retry','__file__':str(HERE/'run_clock_round1.py')}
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
 (BASE/'clock-five-seeds-clean-results.json').write_text(json.dumps(accepted))
 ledger.write_text(json.dumps({'status':'COMPLETED','accepted':accepted,'attempts':attempts}))
 print(json.dumps({'status':'COMPLETED','uncontended_results':20,'retries':len(attempts),'results':[{'seed':x['seed'],'label':x['label'],'performance':x['performance']} for x in accepted]}))

if __name__=='__main__':main()
