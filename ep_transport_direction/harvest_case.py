"""Verify all 16 ranks and preserve eight receiver-card traces locally."""
import base64
import hashlib
import json
from pathlib import Path
import shlex


def harvest(case, destination, run_jump):
    node64=base64.b64encode((Path(__file__).parent/'harvest_case_node.py').read_bytes()).decode()
    remote='''import concurrent.futures,json,shlex,subprocess
case=CASE
node64=NODE64
def read(index):
 code='import base64;exec(base64.b64decode('+repr(node64)+'))'
 command=shlex.join(['docker','exec',case['container'],case['python'],'-c',code,
  case['root'],case['name'],case['transport'],str(index)])
 host=case['sender'] if index==0 else case['receiver']
 r=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.'+str(host),command],capture_output=True,text=True,timeout=45)
 assert r.returncode==0,'Completed artifact reader failed on node '+str(index)
 return json.loads(r.stdout)
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:nodes=list(pool.map(read,[0,1]))
print(json.dumps(nodes))
'''.replace('CASE',repr({k:v for k,v in case.items() if k!='controller'})).replace('NODE64',repr(node64))
    nodes=json.loads(run_jump('python3 -',input_data=remote.encode(),timeout=90))
    rounds={};summaries={};clock_hashes=set()
    for node in nodes:
        for rank in range(node['node']*8,node['node']*8+8):
            prefix='rank%02d/'%rank;files=node['files']
            m=json.loads(files[prefix+'manifest.json'])
            assert m['rank']==rank and m['actual_world']==16 and m['native_peer_count']==16
            assert m['deployment']['revision']==case['revision']
            assert m['clock_package']=='0.3.0'
            clock_hashes.add(m['clock_module_sha256'])
            assert json.loads(files[prefix+'progress.json'])['stage']=='closed'
            summaries[rank]=json.loads(files[prefix+'summary.json'])
            assert [r['peer'] for r in summaries[rank]]==list(range(8,16))
            assert all(r['status']=='PASS' and r['samples']==5 and r['bytes_per_sender']==61440 for r in summaries[rank])
            if case['transport']=='urma':
                assert m['endpoint_selection']=='first UBC_CTP link'
                assert all(r['lane']==0 and r['bw_coeff'] is None for r in summaries[rank])
            rounds[rank]=[json.loads(x) for x in files[prefix+'rounds.jsonl'].splitlines()]
            assert len(rounds[rank])==64 and all(r['valid'] for r in rounds[rank])
    assert set(rounds)==set(range(16))
    assert clock_hashes=={'0de6f9e3671b30855bd5e4a2f8280811f363d27ff7ea6aa6b8eb7ee73ed05ba2'}
    assert all(summaries[r]==summaries[0] for r in range(16))
    for i in range(64):
        rows=[rounds[r][i] for r in range(16)]
        assert len({(x['peer'],x['iteration'],x['profile']) for x in rows})==1
        assert len({x['clock']['reference_cycle'] for x in rows})==1
        assert len({x['clock']['cycles_per_us'] for x in rows})==1
    traces=[];profiles={}
    for peer in range(8,16):
        stem='hccl_exact-peer%02d'%peer if case['transport']=='mem' else 'peer%02d-lane0'%peer
        content=nodes[0]['files']['rank00/'+stem+'.perfetto.json']
        profile=json.loads(nodes[0]['files']['rank00/'+stem+'-profile.json'])
        events=[e for e in json.loads(content)['traceEvents'] if e['ph']=='X']
        assert len(events)==(50 if case['transport']=='mem' else 12)
        assert all(e['dur']>=0 for e in events)
        profiles[peer]=profile
        traces.append((stem,content))
    destination.mkdir(parents=True,exist_ok=True)
    for node in nodes:
        for relative,content in node['files'].items():
            p=destination/('node%d'%node['node'])/relative;p.parent.mkdir(parents=True,exist_ok=True)
            p.write_text(content,encoding='utf-8',newline='\n')
    deliveries=[]
    for stem,content in traces:
        p=destination/(stem+'.perfetto.json');p.write_text(content,encoding='utf-8',newline='\n')
        deliveries.append(dict(path=str(p),sha256=hashlib.sha256(p.read_bytes()).hexdigest()))
    record=dict(status='PASS',ranks_verified=16,rounds_per_rank=64,common_reference_verified=True,
        sender='7.248.102.'+str(case['sender']),receiver='7.248.102.'+str(case['receiver']),transport=case['transport'],
        cases=[dict(s,profile_global_us=profiles[s['peer']]['global_us'],
            profile_completion_wait_us=profiles[s['peer']].get('mte3_drain_us',profiles[s['peer']].get('cq_wait_us')))
            for s in summaries[0]],perfetto=deliveries)
    (destination/'verification.json').write_text(json.dumps(record,indent=2),encoding='utf-8')
    return record
