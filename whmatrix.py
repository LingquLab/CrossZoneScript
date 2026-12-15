from pathlib import Path
import traceback,sys,subprocess,json,re,statistics
p=Path(__file__).with_name('k2h02.py')
s=p.read_text(encoding='utf-8').split('def main():')[0].replace('k2-templates','whcl5-templates').replace('hyperinstance-k2sqb','hyperinstance-whcl5').replace('[7,3,6,4]','[7,2,8,1]')
exec(compile(s,str(p),'exec'))
f=Path(__file__).resolve().with_name('k2final.py').read_text(encoding='utf-8')
exec(f[f.index('def scoped('):f.index('\ndef main():')])
def job(t,i,timeout):
    path=r/('huabei3-32p-'+t)/str(i)/'execution'
    script=path/('distribution.py' if t=='mpich-nemesis-probe' and i==1 else 'script.py')
    print(t,i,flush=True)
    a=subprocess.run([sys.executable,'-X','utf8',str(script)],capture_output=True,timeout=timeout)
    (path/'stdout.log').write_bytes(a.stdout)
    (path/'stderr.log').write_bytes(a.stderr)
    rows=[]
    for line in a.stdout.decode(errors='replace').splitlines():
        if not line.startswith('{'):continue
        j=json.loads(line)
        if not j.get('stage'):continue
        rows.append(j)
        print({k:v for k,v in j.items() if k in 'stage artifact exit passed workers rank_counts version idle categories errors reported_check acl_event_us rank_GBps machine_count requested_ranks summary'.split()},flush=True)
    if a.returncode:print('errors',re.findall('line [0-9]+|[A-Za-z]+Error|TimeoutExpired',a.stderr.decode(errors='ignore'))[-14:])
    assert not a.returncode and rows
    return rows[-1]
def main():
    print('experiment',tag,flush=True)
    staged=[json.loads(l) for l in (r.parent/'stage.log').read_text(encoding='utf-8-sig').splitlines() if l.startswith('{')]
    assert {x.get('artifact') for x in staged if x.get('exits')==[0]*4}=={'tilexr','archive','hccl'}
    for i in range(4):
        assert call(i,'npu-smi info').lower().count(b'no running processes')==8
    global build
    if b'volume_ok' in call(0,'if test -w /home/ma-user/work; then echo volume_ok; fi'):
        build='/home/ma-user/work/tilexr-opt/whcl5/host-cache-55c9329a'
    src=scoped(init())
    assert sha(src.encode())=='8339349e1dbd25b49d8785c7a749247ad4baf4c650d9eecd112eef5846686f3d'
    deploy('Final',src)
    results={'B':[],'Final':[]}
    for n,k in enumerate(['B','Final','Final','B','B','Final']):
        results[k].append(run(k,n))
        (cache/'scores.json').write_text(json.dumps(results))
    print('median',{k:statistics.median(v) for k,v in results.items()})
    j=job('archive-perf',1,900)
    assert j['exit']==0 and j['results'][0]['passed'] and sum(' PASS ' in l for l in j['summary'])==5
    for i in range(4):call(i,'mkdir -p '+root+'/mpi')
    assert job('mpich-nemesis-build',1,1500)['stage']=='controller_built'
    j=job('mpich-nemesis-probe',1,480)
    assert j['stage']=='staged' and len(j['workers'])==3 and all(w['exit']==0 for w in j['workers'])
    j=job('mpich-nemesis-probe',2,240)
    assert j['passed'] and j['exit']==0
    h=r/'huabei3-32p-hccl-aicpu/5/execution/script.py'
    old=h.read_text(encoding='utf-8')
    line,=[l for l in old.splitlines() if 'state = json.loads((tile /' in l]
    replacement="""        result = json.loads((tile / 'stdout.log').read_text(encoding='utf-8-sig').strip().splitlines()[-1])
        assert result['artifact']=='archive' and result['exit']==0 and result['results'][0]['passed'] is True
        assert sum(' PASS ' in row for row in result['summary'])==5
        state = dict(status='EXITED',exit_code=result['exit'])"""
    try:
        h.write_text(old.replace(line,replacement).replace('time.monotonic() + 950','time.monotonic() + 15'),encoding='utf-8')
        j=job('hccl-aicpu',11,960)
        assert j['stage']=='passed' and j['reported_check']=='success' and j['requested_ranks']==32
        print('matrix complete')
    finally:h.write_text(old,encoding='utf-8')
if __name__=='__main__':
    try:main()
    except Exception as exc:print('STOP',type(exc).__name__,[(f.name,f.lineno) for f in traceback.extract_tb(exc.__traceback__)[-7:]])
