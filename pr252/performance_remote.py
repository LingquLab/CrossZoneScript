"""Matched candidate Dispatch timings; retain all samples and stop on failure."""
from pathlib import Path
import os, sys, json, subprocess, hashlib, statistics, math

root = Path('/home/ma-user/work/pr252-b12d6fac/ma-0')
report = root/'performance-candidate-4096-r1.json'
assert not report.exists(), 'do not overwrite prior measurements'
manifest = json.loads((root/'build-manifest.json').read_text())
for rel, digest in manifest.items():
    assert hashlib.sha256((root/rel).read_bytes()).hexdigest() == digest, rel
env = dict(os.environ, PR252_ROOTINFO_PATH=str(root/'rootinfo-eid-only.json'))
result = {'host':'ma-0','candidate':'5b333d56b6815f636fceaf8dc74f859c39040338',
          'rows':4096,'warmupPerRun':1,'measuredPerRun':5,'order':['udma','ccu','ccu','udma'],
          'tickFrequencyHz':None,'timing':'ACL event on rank-local AIV stream; includes original copies and Dispatch; excludes host init and output validation',
          'bandwidthDefinition':'equal-peer useful TX bytes / rank-local ACL event duration; includes copies; not an independently timed link rate',
          'artifacts':manifest,'rootinfoSha256':hashlib.sha256(Path(env['PR252_ROOTINFO_PATH']).read_bytes()).hexdigest(),
          'runs':[],'status':'running'}

def stats(values):
    assert values and all(math.isfinite(v) and v>0 for v in values)
    return {'median':statistics.median(values),'min':min(values),'max':max(values)}

try:
    for index, transport in enumerate(result['order']):
        name='candidate-perf-4096-r1-%d-%s'%(index+1,transport)
        p=subprocess.run([sys.executable,str(root/'dispatch_remote.py'),name,'candidate',transport,'4096','6'],
                         env=env,capture_output=True,text=True,timeout=620)
        (root/(name+'.runner.stdout')).write_text(p.stdout)
        (root/(name+'.runner.stderr')).write_text(p.stderr)
        run=json.loads((root/'runs'/name/'result.json').read_text())
        entry={'case':name,'transport':transport,'exitCode':p.returncode,
               'cleanupConfirmed':run['cleanupConfirmed'],'configurationRows':run.get('configurationRows',[])}
        result['runs'].append(entry)
        assert p.returncode==0 and run['cleanupConfirmed'] and run['exitCodes']==[0]*8, name
        samples=json.loads((root/'runs'/name/'samples.json').read_text())
        assert len(samples)==48
        for sample in samples:
            assert not any(sample[k] for k in ('bad','guardBad','status','kernelStatus'))
            assert all(sample['tx%d'%peer]==(0 if peer==sample['rank'] else 4096*7168) for peer in range(8))
            assert sample['eventUs']>0 and sample['remoteTicks']>0
        entry['formalSamples']=[s for s in samples if s['epoch']>1]
        assert len(entry['formalSamples'])==40
        report.write_text(json.dumps(result,indent=2))
    summaries={}
    for transport in ('udma','ccu'):
        samples=[s for run in result['runs'] if run['transport']==transport for s in run['formalSamples']]
        rank_rows=[]
        for rank in range(8):
            rows=[s for s in samples if s['rank']==rank]
            assert len(rows)==10
            row={'rank':rank,'eventUs':stats([s['eventUs'] for s in rows]),
                 'effectiveGBpsPerPeer':stats([4096*7168/s['eventUs']/1000 for s in rows]),
                 'remoteTicks':stats([s['remoteTicks'] for s in rows]),
                 'stageTicks':stats([s['stageTicks'] for s in rows])}
            if transport=='ccu':
                row['routePrepareTicks']=stats([s['routePrepareTicks'] for s in rows])
                row['commonTicks']=stats([s['ccuCommonEndTicks']-s['ccuWorkBeginTicks'] for s in rows])
            rank_rows.append(row)
        summaries[transport]={'perRank':rank_rows,'pooledEventUs':stats([s['eventUs'] for s in samples])}
    result['summaries']=summaries
    result['ccuEventTimeChangePercentByRank']=[100*(summaries['ccu']['perRank'][r]['eventUs']['median']/summaries['udma']['perRank'][r]['eventUs']['median']-1) for r in range(8)]
    result['status']='passed'
except Exception as error:
    result.update(status='failed',errorClass=type(error).__name__,detail=str(error)[:700])
finally:
    report.write_text(json.dumps(result,indent=2))
export={k:v for k,v in result.items() if k not in ('runs','artifacts')}
export['runs']=[{k:v for k,v in run.items() if k!='formalSamples'} for run in result['runs']]
export['rawSamplesSavedAt']=str(report)
print(json.dumps(export))
raise SystemExit(0 if result['status']=='passed' else 1)
