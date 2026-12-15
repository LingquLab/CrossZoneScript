import whfast,whjetty as w
from pathlib import Path
import time,json
probe="""import sys,time,runpy,json
from pathlib import Path
sys.argv=sys.argv[1:]
sys.path.insert(0,str(Path(sys.argv[0]).resolve().parents[1]/'share/tilexr-unitest'))
from controller.cluster import ClusterGroup
old=ClusterGroup._rank_rpc
def timed(self,op,payload,*a,**kw):
    begin=time.monotonic()
    result=old(self,op,payload,*a,**kw)
    print('PHASETIME',payload.get('phase',op),round(time.monotonic()-begin,4),flush=True)
    return result
ClusterGroup._rank_rpc=timed
runpy.run_path(sys.argv[0],run_name='__main__')
"""
original=whfast.transform
def instrument(*a):
    s=original(*a)
    anchor='with log.open("wb") as f:'
    assert s.count(anchor)==1
    s=s.replace(anchor,"import time\nargs=['python3','-c',"+repr(probe)+"]+args\nbegin=time.monotonic()\n"+anchor)
    anchor="j=json.loads((output/'result.json').read_text())"
    return s.replace(anchor,"print(json.dumps(dict(stage='controller',seconds=round(time.monotonic()-begin,2),phases=[line.split()[1:3] for line in log.read_text(errors='replace').splitlines() if line.startswith('PHASETIME ')])),flush=True)\n"+anchor)
whfast.transform=instrument
def main():
    print('pilot',w.cache.name,flush=True)
    whfast.run(w,'host-2f9260aaFinal',w.base,3,True)
    for _ in range(600):
        states=[]
        for k,i in [('bell',2),('order',1)]:
            p=Path.cwd()/('runs/whcl5-'+k)/str(i)/'execution/execution.json'
            states.append(json.loads(p.read_text(encoding='utf-8-sig')).get('status') if p.exists() else None)
        if states==['EXITED','EXITED']:break
        time.sleep(4)
    else:raise SystemExit('occupied')
    start=time.monotonic()
    whfast.run(w,'host-2f9260aaFinal',w.base,3)
    wall=time.monotonic()-start
    print('pilot wall',round(wall,2),'old interval ratio',round(3*93.4/wall,2))
    for f in w.cache.glob('*.log'):
        for line in f.read_text(errors='replace').splitlines():
            if line.startswith('{'):
                row=json.loads(line)
                if row.get('stage')=='controller':print(row)
if __name__=='__main__':main()
