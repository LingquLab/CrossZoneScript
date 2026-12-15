import json,statistics,time,subprocess,sys,math
from pathlib import Path
def transform(s,folder,digest,count,base):
    for a,b in [('tilexr/install-off',folder),(base,digest),('"--batches","1"','"--batches","%d"'%count)]:
        assert a in s,a
        s=s.replace(a,b)
    a=s.index('metrics=[]')
    b=s.index("'''",a)
    return s[:a]+"""j=json.loads((output/'result.json').read_text())
m=j['measurement']
assert code==0 and j['status']=='passed' and j['operator_result']['status']=='passed'
assert m['method']=='acl_event' and m['status']=='valid' and m['iterations']==100 and m['warmup']==30
ranks=set(map(str,range(32)))
assert set(m['per_rank'])==ranks
times=m['maximum_rank_batch_average_us']['samples_us']
assert len(times)==len(j['event_batches'])==m['batches']==COUNT
for batch in j['event_batches']:
    assert set(batch['validate'])==ranks and all(r['status']=='passed' for r in batch['validate'].values())
assert all(x>0 for x in times)
print(json.dumps(dict(stage='passed',validated_ranks=32,us=times)),flush=True)
""".replace('COUNT',str(count))+s[b:]
def run(w,folder,digest,count=3,check_only=False):
    start=time.monotonic()
    d=w.r/'huabei3-32p-tilexr-perf'
    name=w.cache.name+'-'+folder+'-'+str(time.time_ns())+'.py'
    p=d/'1/execution/script.py'
    s=transform(p.read_text(encoding='utf-8'),folder,digest,count,w.base)
    p.with_name(name).write_text(s,encoding='utf-8')
    q=d/'3/execution/script.py'
    wrapper=q.read_text(encoding='utf-8').replace('"script.py"','"'+name+'"')
    prefix=wrapper[:wrapper.index('exec(compile(source,')]
    space={'__file__':str(q.with_name(name))}
    exec(compile(prefix,'rpc-filter','exec'),space)
    fixed=space['source']
    compile(fixed,'batch','exec')
    import ast
    remote,=[node.value for node in ast.walk(ast.parse(fixed)) if isinstance(node,ast.Constant) and isinstance(node.value,str) and 'validated_ranks=32' in node.value]
    compile(remote,'remote','exec')
    p.with_name(name).write_text(fixed,encoding='utf-8')
    print('batch syntax checked',flush=True)
    if check_only:return
    a=subprocess.run([sys.executable,'-X','utf8',str(p.with_name(name))],capture_output=True,timeout=900)
    (w.cache/(name+'.log')).write_bytes(a.stdout+a.stderr)
    rows=[json.loads(x) for x in a.stdout.decode(errors='replace').splitlines() if x.startswith('{')]
    print(folder,'wall_s',round(time.monotonic()-start,2),'exit',a.returncode,'stages',[x.get('stage') for x in rows],flush=True)
    assert not a.returncode and rows[-1]['stage']=='passed'
    times=rows[-1]['us']
    assert len(times)==count and all(math.isfinite(t) and t>0 for t in times)
    bw=[1073741.824/t for t in times]
    print('validated 32',times,'GBps',bw,'median',statistics.median(bw),flush=True)
    return bw
def main():
    import whjetty as w
    done=True
    for k,i in [('offset',1),('bell',2),('order',1)]:
        d=Path.cwd()/('runs/whcl5-'+k)/str(i)/'execution'
        p=d/'execution.json'
        state=json.loads(p.read_text(encoding='utf-8-sig')) if p.exists() else {}
        done=done and state.get("status")=="EXITED" and state.get("exit_code")==0
        print(k,state.get('status'),state.get('exit_code'),flush=True)
    logs=sorted((w.r.parent/'host-060ed512').glob('*.log'),key=lambda x:x.stat().st_mtime)
    ts=[f.stat().st_mtime for f in logs]
    if len(ts)>1:print('previous sample intervals', [round(b-a,1) for a,b in zip(ts,ts[1:])])
    run(w,"host-2f9260aaFinal",w.base,3,check_only=not done)
if __name__=='__main__':main()
