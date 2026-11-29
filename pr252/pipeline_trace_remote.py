"""Run existing SDK markers and summarize group overlap, without clock assumptions."""
from pathlib import Path
import subprocess, os, sys, json, re, statistics
root=Path('/home/ma-user/work/pr252-b12d6fac/ma-0')
name='candidate-pipeline-trace-4096-r1'
p=subprocess.run([sys.executable,str(root/'dispatch_remote.py'),name,'candidate-trace','ccu','4096','3'],
    env=dict(os.environ,PR252_ROOTINFO_PATH=str(root/'rootinfo-eid-only.json'),PR252_PHASE_TRACE='1'),
    capture_output=True,text=True,timeout=620)
(root/(name+'.runner.stdout')).write_text(p.stdout)
(root/(name+'.runner.stderr')).write_text(p.stderr)
run=json.loads((root/'runs'/name/'result.json').read_text())
result={'case':name,'exitCode':p.returncode,'cleanupConfirmed':run['cleanupConfirmed'],
        'configurationRows':run.get('configurationRows',[]),'units':'raw device ticks; profiling enabled; diagnostic only',
        'rankSummaries':[],'rank0Timeline':[]}
if p.returncode==0 and run['cleanupConfirmed']:
    for rank in range(8):
        lines=(root/'runs'/name/('rank%d.log'%rank)).read_text().splitlines()
        phases=[dict((k,int(v)) for k,v in re.findall(r'(\w+)=(\d+)',line)) for line in lines if line.startswith('dispatch_phase ')]
        assert phases,'profiling records absent'
        rows=[]
        for epoch in (2,3):
            bycore={core:[x for x in phases if x['epoch']==epoch and x['core']==core] for core in range(8)}
            assert all(bycore.values())
            groups=[];current=None
            for mark in bycore[0]:
                event=mark['event'];tick=mark['tick']
                if event==200:
                    current={'group':len(groups),'stageBegin':tick};groups.append(current)
                elif current is not None and event in (201,202,203,204,205,206):
                    current[{201:'stageEnd',202:'joinEnd',203:'publishEnd',204:'ackWaitBegin',205:'ackWaitEnd',206:'commit'}[event]]=tick
            assert len(groups)==6 and all('commit' in g for g in groups)
            for core in range(1,8):
                starts=[x['tick'] for x in bycore[core] if x['event']==200]
                ends=[x['tick'] for x in bycore[core] if x['event']==201]
                assert len(starts)==len(ends)==6
                for g,a,b in zip(groups,starts,ends):g.setdefault('workerStages',[]).append({'core':core,'begin':a,'end':b})
            first=groups[0]['stageBegin']
            for group in groups:
                for key in list(group):
                    if key not in ('group','workerStages'):group[key]-=first
                for worker in group.get('workerStages',[]):worker['begin']-=first;worker['end']-=first
            summary={'epoch':epoch,'stageTicks':sum(g['stageEnd']-g['stageBegin'] for g in groups),
                     'joinTicks':sum(g['joinEnd']-g['stageEnd'] for g in groups),
                     'metadataTicks':sum(g['publishEnd']-g['joinEnd'] for g in groups),
                     'ackWaitTicks':sum(g.get('ackWaitEnd',0)-g.get('ackWaitBegin',0) for g in groups),
                     'commitIntervals':[groups[i]['commit']-groups[i-1]['commit'] for i in range(1,6)]}
            rows.append(summary)
            if rank==0:result['rank0Timeline'].append({'epoch':epoch,'groups':groups})
        result['rankSummaries'].append({'rank':rank,'samples':rows})
    result['status']='passed'
else:result.update(status='failed',rankChecks=run.get('rankChecks'),detail=run.get('detail'))
(root/'pipeline-trace-analysis-r1.json').write_text(json.dumps(result,indent=2))
print(json.dumps(result));raise SystemExit(0 if result['status']=='passed' else 1)
