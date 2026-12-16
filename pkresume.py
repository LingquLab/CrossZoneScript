from pkmap import p
import re,statistics
folders=['host-92cc8a77Final','host-527f9972Owned']
def existing(task):
    d=p.Path.cwd()/('runs/pktf2-'+task+'/1/execution')
    for _ in range(240):
        state=p.json.loads((d/'execution.json').read_text(encoding='utf-8-sig'))
        if state.get('status')=='EXITED':break
        p.time.sleep(5)
    else:raise SystemExit('prior run active')
    tag,=re.findall(r'^(?:medium|small repeat) (host-[a-f0-9]{8})$',(d/'stdout.log').read_text(errors='replace'),re.M)
    done=set()
    for f in (p.root/tag).glob('*.py.log'):
        idx,=[i for i,v in enumerate(folders) if v in f.name]
        for line in f.read_text(errors='replace').splitlines():
            if not line.startswith('{'):continue
            j=p.json.loads(line)
            if j.get('stage')!='passed':continue
            assert j['validated_ranks']==32 and len(j['us'])==5 and min(j['us'])>0
            done.add((idx,j.get('kib',j.get('mib',0)*1024)))
    print('saved',task,sorted(done),flush=True)
    return done
def main():
    completed=existing('medium')|existing('reverse')
    medium=[65536,131072,262144,524288]
    assert all((0,k) in completed for k in medium)
    jobs=[(1,medium),(1,[16,4096]),(0,[16,4096]),(0,[512,16384]),(1,[512,16384])]
    s=p.Path(__file__).with_name('pkreverse.py').read_text()
    s=s[:s.index('        receipt=')]+'''        for idx,group in jobs:
            folder=folders[idx]
            c.whfast.group=[k for k in group if (idx,k) not in completed]
            if not c.whfast.group:continue
            for attempt in range(6):
                before=set(w.cache.glob('*.py.log'))
                try:
                    records=c.whfast.run(w,folder,w.base,5)
                    break
                except AssertionError:
                    f,=set(w.cache.glob('*.py.log'))-before
                    rows=[p.json.loads(x) for x in f.read_text(errors='replace').splitlines() if x.startswith('{')]
                    if len(rows)!=1 or rows[0].get('stage')!='occupancy' or False not in rows[0].get('idle',[]):raise
                    print('waiting',rows[0]['idle'],flush=True)
                    if attempt==5:raise SystemExit('workers busy')
                    p.time.sleep(20)
'''+s[s.index('            for r in records:'):]
    s=s.replace("print('small repeat'", "print('resume sizes'")
    exec(compile(s,'resume','exec'),dict(__file__=__file__,__name__='__main__',jobs=jobs,completed=completed))
if __name__=='__main__':main()
