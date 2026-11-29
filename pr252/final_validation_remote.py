"""Validate larger packets on fallback routes, then compare matched URMA/CCU."""
from pathlib import Path
import subprocess,sys,os,json,hashlib,statistics,math
root=Path('/home/ma-user/work/pr252-b12d6fac/ma-0');report=root/'pipeline-final-p512-r1.json'
assert not report.exists()
cases=[('mixed','ccu',2,{'PR252_MIXED_ROUTES':'1'}),('sparse','ccu',2,{'PR252_SHUFFLE_ROUTES':'1'}),
       ('udma-a','udma',6,{}),('ccu-a','ccu',6,{}),('ccu-b','ccu',6,{}),('udma-b','udma',6,{})]
result={'runtimeRevision':'5b333d56b6815f636fceaf8dc74f859c39040338',
        'probeRevision':'e3c10684250afc8e53fc4ec235b200ed83e7dabe','packetTokens':512,
        'status':'running','runs':[],'tickFrequencyHz':None,'rows':4096,
        'timing':'ACL event after Arm and before Dispatch launch; original copies included; Arm host duration separate'}
def stats(values):
    assert values and all(math.isfinite(v) and v>=0 for v in values)
    return {'median':statistics.median(values),'min':min(values),'max':max(values)}
try:
    reg=json.loads((root/'overlap-regression-r1.json').read_text());assert reg['status']=='passed'
    for rel,digest in reg['artifacts'].items():assert hashlib.sha256((root/rel).read_bytes()).hexdigest()==digest,rel
    for label,transport,count,extra in cases:
        name='pipeline-final-p512-r1-'+label
        print('FINAL_CASE_START '+name,flush=True)
        env=dict(os.environ,PR252_ROOTINFO_PATH=str(root/'rootinfo-eid-only.json'),PR252_PACKET_TOKENS='512',**extra)
        p=subprocess.run([sys.executable,str(root/'dispatch_remote.py'),name,'pipeline-reference',transport,'4096',str(count)],
            capture_output=True,text=True,env=env,timeout=620)
        (root/(name+'.stdout')).write_text(p.stdout);(root/(name+'.stderr')).write_text(p.stderr)
        d=json.loads((root/'runs'/name/'result.json').read_text())
        entry={'case':name,'transport':transport,'label':label,'exitCode':p.returncode,
               'cleanupConfirmed':d['cleanupConfirmed'],'configurationRows':d.get('configurationRows',[])}
        result['runs'].append(entry)
        assert p.returncode==0 and d['cleanupConfirmed'] and d['exitCodes']==[0]*8,name
        samples=json.loads((root/'runs'/name/'samples.json').read_text());assert len(samples)==8*count
        for s in samples:
            assert not any(s[k] for k in ('bad','guardBad','status','kernelStatus'))
            assert all(s['tx%d'%peer]==(0 if peer==s['rank'] else 4096*7168) for peer in range(8))
        entry['formalSamples']=[s for s in samples if s['epoch']>1]
        report.write_text(json.dumps(result,indent=2));print('FINAL_CASE_PASS '+name,flush=True)
    result['summaries']={}
    for transport in ('udma','ccu'):
        samples=[s for r in result['runs'] if r['transport']==transport and r['label'] not in ('mixed','sparse') for s in r['formalSamples']]
        ranks=[]
        for rank in range(8):
            rows=[s for s in samples if s['rank']==rank];assert len(rows)==10
            entry={'rank':rank,'sampleCount':len(rows)}
            for field in ['eventUs','armHostUs','remoteTicks','stageTicks','routePrepareTicks','publishTicks','ccuWaitTicks','finalDrainTicks']:
                if field in rows[0]:entry[field]=stats([s[field] for s in rows])
            entry['effectiveGBpsPerPeer']=stats([4096*7168/s['eventUs']/1000 for s in rows])
            if transport=='ccu':entry['commonTicks']=stats([s['ccuCommonEndTicks']-s['ccuWorkBeginTicks'] for s in rows])
            ranks.append(entry)
        result['summaries'][transport]=ranks
    result['ccuTimeChangePercentByRank']=[100*(result['summaries']['ccu'][r]['eventUs']['median']/result['summaries']['udma'][r]['eventUs']['median']-1) for r in range(8)]
    result['status']='passed'
except Exception as error:result.update(status='failed',errorClass=type(error).__name__,detail=str(error)[:700])
finally:report.write_text(json.dumps(result,indent=2))
export={k:v for k,v in result.items() if k!='runs'}
export['runs']=[{k:v for k,v in run.items() if k!='formalSamples'} for run in result['runs']]
export['savedResult']=str(report)
print(json.dumps(export),flush=True);raise SystemExit(0 if result['status']=='passed' else 1)
