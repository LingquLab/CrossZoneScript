"""Explain only the stopped prelaunch gate, with read-only scoped NPU queries."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import argparse,json,sys
import combine_ep16_correctness as runner
from combine_b45a6f4_prepare import REVISION,HOSTS,DESTINATION
from combine_each_occupancy_diagnostic import REMOTE as LEGACY_DIAGNOSTIC
NATIVE=r'''
root=Path(destination)
record=json.loads((root/'.combine-deployment.json').read_text())
assert record['commit']==revision
relative='tests/megamoe_pooled/combine_occupancy.py'
assert hashlib.sha256((root/relative).read_bytes()).hexdigest()==record['files'][relative]
sys.path.insert(0,str(root/'tests/megamoe_pooled'))
import combine_occupancy as native_occupancy
from concurrent.futures import ThreadPoolExecutor
with ThreadPoolExecutor(max_workers=8) as pool:
    devices=list(pool.map(native_occupancy.probe_device,range(8)))
assert [row['device'] for row in devices]==list(range(8))
state='indeterminate' if any(d['state']=='indeterminate' for d in devices) else ('busy' if any(d['state']=='busy' for d in devices) else 'idle')
result['native_probe']={'status':state,'safe_to_use':state=='idle','devices':[
    {'id':d['device'],'state':d['state'],'pid_count':len(d['pids'])} for d in devices]}
print('CZD_B45_OCCUPANCY '+json.dumps(result,sort_keys=True))
'''

def program(host):
    checker=Path(__file__).with_name('combine_npu_status.py').read_text(encoding='utf-8')
    legacy=LEGACY_DIAGNOSTIC.rsplit("print('CZD_EACH_OCCUPANCY_DIAGNOSTIC ",1)[0]
    return ('host='+repr(host)+'\nrevision='+repr(REVISION)+'\ndestination='+repr(DESTINATION)+
            '\nchecker='+repr(checker)+'\n'+legacy+'\n'+NATIVE)

def main():
    p=argparse.ArgumentParser();p.add_argument('--args-file',type=Path,required=True)
    args=json.loads(p.parse_args().args_file.read_text(encoding='utf-8'))
    assert args['revision']==REVISION and args['run_name']=='combine-6162-b45a6f4-plain-1ed7f350254b'
    saved=json.loads(Path('combine-6162-b45a6f4-plain-summary.json').read_text(encoding='utf-8'))
    assert saved['revision']==REVISION and saved['run_name']==args['run_name'] and saved['launch_state']=='PRELAUNCH' and saved['npu_launched'] is False
    result={'status':'BLOCKED','subject_task':'combine-6162-b45a6f4-plain-profile-20261221','subject_iteration':1,
        'revision':REVISION,'run_name':saved['run_name'],'read_only':True,'npu_launched':False,'saved_gate':[]}
    for gate in saved.get('availability',[])[-2:]:
        result['saved_gate'].append({'attempt':gate['attempt'],'hosts':[{k:s[k] for k in ('host','status','safe_to_use','devices','wait','error') if k in s} for s in gate['hosts']]})
    with ThreadPoolExecutor(max_workers=2) as pool:
        nodes=list(pool.map(lambda host:runner.remote_program(host,program(host),'CZD_B45_OCCUPANCY ',125),HOSTS))
    result['nodes']=nodes
    ok=all(n.get('read_only') and n.get('npu_launched') is False and 'native_probe' in n for n in nodes)
    result['status']='PASS' if ok else 'BLOCKED'
    result['both_sources_idle']=ok and all(n.get('safe_to_use') and n['native_probe']['safe_to_use'] for n in nodes)
    Path('combine-6162-b45a6f4-occupancy-diagnostic.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    text=json.dumps(result,sort_keys=True);assert len(text.encode())<22000
    print(text,file=sys.stdout if ok else sys.stderr)
    return 0 if ok else 1
if __name__=='__main__':
    try:sys.exit(main())
    except Exception as error:
        print(json.dumps({'status':'BLOCKED','category':type(error).__name__,'read_only':True,'npu_launched':False}),file=sys.stderr);sys.exit(1)
