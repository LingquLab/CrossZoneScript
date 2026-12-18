# Copyright (c) 2026 TileXR Project.
# 用64P真实完整采样检查SDK合并与边界，保留超限/缺失/冲突反例。
from connection import root,evidence
import json,sys,copy,re,subprocess,os,uuid
sdk=evidence/'sdk';sys.path.insert(0,str(sdk/'tools/profiling/python'))
from tilexr_profiling.manifest import load_manifest,merge_manifest_shards,attach_completion
from tilexr_profiling.model import ProfilingInputError
mapping=sdk/'src/collectives/kernels/tilexr_alltoall_a5.mapping.json'
expected=json.loads((evidence/'cases/baseline-c192-wide-profile-expected/0.json').read_text());cap=evidence/'profile-evidence/baseline-c192-wide-profile/profile'/expected['capture_id'];dest=evidence/'sdk-boundaries';dest.mkdir(exist_ok=True)
shards=[max(cap.glob('rank-%d.records.bin.manifest-*.json'%rank),key=lambda p:int(re.search(r'manifest-(\d+)\.json$',p.name).group(1))) for rank in range(64)];checks=[]
def reject(name,op,pattern='budget'):
 try:op()
 except ProfilingInputError as e:
  assert re.search(pattern,str(e),re.I),(name,str(e));checks.append({'check':name,'status':'PASS','rejection':str(e)});return
 raise AssertionError(name+' unexpectedly accepted')
merged=merge_manifest_shards(expected,shards,mapping);raw=json.dumps(merged,separators=(',',':')).encode();assert 4*1024*1024<len(raw)<16*1024*1024
checks.append({'check':'complete-64P-merge','status':'PASS','compact_bytes':len(raw),'participants':len(merged['participants'])})
p=dest/'oversize-file.json';p.write_bytes(b' '*(16*1024*1024+1));reject('file16MiB',lambda:load_manifest(p,mapping))
x=copy.deepcopy(expected);x.setdefault('attributes',{})['padding']=['x'*(3*1024*1024) for i in range(6)];reject('aggregate-memory18MiB',lambda:load_manifest(x,mapping))
x=copy.deepcopy(expected);x.setdefault('attributes',{})['padding']=[0]*655361;reject('manifest655360nodes',lambda:load_manifest(x,mapping),'node|budget')
x=json.loads(shards[0].read_text());x.setdefault('attributes',{})['padding']='x'*(4*1024*1024);reject('shard4MiB',lambda:merge_manifest_shards(expected,[x],mapping))
p=dest/'oversize-snapshot.json';p.write_bytes(b' '*(4*1024*1024+1));reject('snapshot4MiB',lambda:attach_completion(expected,p))
reject('duplicate-shard',lambda:merge_manifest_shards(expected,[shards[0],shards[0]],mapping),'duplicate|unexpected')
x=json.loads(shards[0].read_text());x['capture_id']=str(uuid.uuid4());reject('conflicting-capture',lambda:merge_manifest_shards(expected,[x],mapping),'mismatch|binding')
x=merge_manifest_shards(expected,shards[:-1],mapping);assert x['missing_shard_ranks']==[63];checks.append({'check':'missing-shard','status':'PASS','missing_ranks':[63]})
manifest=dest/'manifest.json';manifest.write_bytes(raw);cmd=[sys.executable,'-m','tilexr_profiling','--mapping',str(mapping),'--manifest',str(manifest),'--output-dir',str(dest/'missing-records'),'--artifacts','json']
for rank in range(63):cmd+=['--records',str(cap/('rank-%d.records.bin'%rank))]
p=subprocess.run(cmd,env=dict(os.environ,PYTHONPATH=str(sdk/'tools/profiling/python')),capture_output=True,timeout=240);(dest/'missing-records.err').write_bytes(p.stderr);assert p.returncode==2
analysis=json.loads((dest/'missing-records/analysis.json').read_text());assert analysis['provenance']['completeness']['missing_stream_count']==48;checks.append({'check':'missing-records','status':'PASS','missing_streams':48,'exit':2})
p=subprocess.run([sys.executable,'-m','unittest','discover','-s','tests/profiling/python','-v'],cwd=sdk,env=dict(os.environ,PYTHONPATH=str(sdk/'tools/profiling/python')),capture_output=True,timeout=120);(dest/'unittest.out').write_bytes(p.stdout);(dest/'unittest.err').write_bytes(p.stderr);assert p.returncode==0;checks.append({'check':'existing-python-suite','status':'PASS','summary':p.stderr.decode(errors='replace')[-140:]})
result={'sdk_revision':'08a18780ee0c9453878b1f4d2a29dfaf6c3f9216','checks':checks};(dest/'summary.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))
