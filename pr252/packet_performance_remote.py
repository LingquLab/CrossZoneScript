"""Compare HBM packet sizes using the reference runtime and corrected timing."""
from pathlib import Path
import os,sys,json,subprocess,hashlib,statistics,math
root=Path('/home/ma-user/work/pr252-b12d6fac/ma-0');batch=int(sys.argv[1]);assert batch in (1,2)
cases=[256,128,512,512,128,256]
result={'runtimeRevision':'5b333d56b6815f636fceaf8dc74f859c39040338',
        'probeRevision':'e3c10684250afc8e53fc4ec235b200ed83e7dabe',
        'batch':batch,'status':'running','runs':[],'tickFrequencyHz':None,
        'timing':'ACL event after CCU Arm and before Dispatch launch; Arm host duration recorded separately'}
report=root/('packet-performance-r1-batch%d.json'%batch)
assert not report.exists(),'do not overwrite existing measurements'
def stats(values):
    assert values and all(math.isfinite(v) and v>=0 for v in values)
    return {'median':statistics.median(values),'min':min(values),'max':max(values)}
try:
    reg=json.loads((root/'overlap-regression-r1.json').read_text());assert reg['status']=='passed'
    for rel,digest in reg['artifacts'].items():assert hashlib.sha256((root/rel).read_bytes()).hexdigest()==digest,rel
    for index in range((batch-1)*3,batch*3):
        tokens=cases[index];variant,transport='pipeline-reference','ccu';name='packet-perf-r1-%d-p%d'%(index+1,tokens)
        print('PERF_CASE_START '+name,flush=True)
        p=subprocess.run([sys.executable,str(root/'dispatch_remote.py'),name,variant,transport,'4096','6'],
            env=dict(os.environ,PR252_ROOTINFO_PATH=str(root/'rootinfo-eid-only.json'),PR252_PACKET_TOKENS=str(tokens)),capture_output=True,text=True,timeout=620)
        (root/(name+'.stdout')).write_text(p.stdout);(root/(name+'.stderr')).write_text(p.stderr)
        run=json.loads((root/'runs'/name/'result.json').read_text())
        result['runs'].append({'case':name,'exitCode':p.returncode,'cleanupConfirmed':run['cleanupConfirmed']})
        report.write_text(json.dumps(result,indent=2))
        assert p.returncode==0 and run['cleanupConfirmed'],name
        print('PERF_CASE_PASS '+name,flush=True)
    summaries={};retained=[]
    for index in range(batch*3):
        tokens=cases[index];variant,transport='pipeline-reference','ccu';name='packet-perf-r1-%d-p%d'%(index+1,tokens)
        run=json.loads((root/'runs'/name/'result.json').read_text());assert run['cleanupConfirmed'] and run['exitCodes']==[0]*8
        samples=json.loads((root/'runs'/name/'samples.json').read_text());assert len(samples)==48
        for s in samples:
            assert not any(s[k] for k in ('bad','guardBad','status','kernelStatus'))
            assert all(s['tx%d'%peer]==(0 if peer==s['rank'] else 4096*7168) for peer in range(8))
        key='packet'+str(tokens);formal=[s for s in samples if s['epoch']>1]
        retained.append({'case':name,'key':key,'formalSamples':formal,'configurationRows':run['configurationRows']})
    for key in sorted(set(r['key'] for r in retained)):
        samples=[s for run in retained if run['key']==key for s in run['formalSamples']]
        ranks=[]
        for rank in range(8):
            rows=[s for s in samples if s['rank']==rank]
            entry={'rank':rank,'sampleCount':len(rows)}
            for field in ['eventUs','armHostUs','remoteTicks','stageTicks','routePrepareTicks','publishTicks','ccuWaitTicks','finalDrainTicks']:
                if field in rows[0]:entry[field]=stats([s[field] for s in rows])
            entry['effectiveGBpsPerPeer']=stats([4096*7168/s['eventUs']/1000 for s in rows])
            if 'ccuWorkBeginTicks' in rows[0]:entry['commonTicks']=stats([s['ccuCommonEndTicks']-s['ccuWorkBeginTicks'] for s in rows])
            ranks.append(entry)
        summaries[key]=ranks
    result.update(status='passed',summaries=summaries,retainedRuns=retained,artifacts=reg['artifacts'])
except Exception as error:result.update(status='failed',errorClass=type(error).__name__,detail=str(error)[:700])
finally:report.write_text(json.dumps(result,indent=2))
export={k:v for k,v in result.items() if k not in ('retainedRuns','artifacts')}
export['configurations']=[{'case':r['case'],'configurationRows':r['configurationRows']} for r in result.get('retainedRuns',[])]
export['savedResult']=str(report)
print(json.dumps(export),flush=True);raise SystemExit(0 if result['status']=='passed' else 1)
