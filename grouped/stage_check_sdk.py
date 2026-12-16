# Copyright (c) 2026 TileXR Project.
# 固定SDK分析版本，确认Host/kernel树不变，并验证预算和元数据冲突边界。
from pathlib import Path
import json,subprocess,sys,copy,uuid,re
root=Path.cwd();revision='fb07def4c2b2fa51bd804b1580835959d58ee58c';source=root/'sdk-sources'/revision;source.mkdir(parents=True,exist_ok=True)
log=root/'sdk-stage.log'
def run(args):
 with log.open('ab') as f:p=subprocess.run(args,cwd=source,stdout=f,stderr=f,timeout=180)
 assert p.returncode==0,'SDK git staging failed'
if not (source/'.git').exists():run(['git','init']);run(['git','remote','add','origin','https://github.com/LingquLab/TileXR.git'])
run(['git','fetch','--depth=1','origin',revision]);run(['git','checkout','--detach',revision])
assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=source,text=True).strip()==revision
product=root/'sources-v2/candidate-fixed';trees={}
for name in ['src/collectives','src/comm','include','src/diagnostics','CMakeLists.txt']:
 values=[subprocess.check_output(['git','-C',str(p),'rev-parse','HEAD:'+name],text=True).strip() for p in [source,product]]
 assert values[0]==values[1],name
 trees[name]=values[0]
sys.path.insert(0,str(source/'tools/profiling/python'))
from tilexr_profiling.manifest import load_manifest,merge_manifest_shards,attach_completion,MAX_MANIFEST_BYTES
from tilexr_profiling.model import ProfilingInputError
mapping=source/'src/collectives/kernels/tilexr_alltoall_a5.mapping.json'
expected=json.loads((root/'case-evidence/free-fixed-profile-01-expected/0.json').read_text());cap=root/'profile-evidence/free-fixed-profile-01/profile'/expected['capture_id']
shards=[json.loads(max(cap.glob('rank-%d.records.bin.manifest-*.json'%rank),key=lambda p:int(re.search(r'manifest-(\d+)\.json$',p.name).group(1))).read_text()) for rank in range(32)]
destination=root/'sdk-boundary-evidence';destination.mkdir(exist_ok=True);checks=[]
def rejected(name,operation,pattern):
 try:operation()
 except ProfilingInputError as e:
  assert re.search(pattern,str(e),re.I),(name,str(e));checks.append({'check':name,'status':'PASS','rejection':str(e)});return
 raise AssertionError(name+' was accepted')
merged=merge_manifest_shards(expected,shards,mapping);encoded=json.dumps(merged,separators=(',',':')).encode()
assert len(encoded)>4*1024*1024 and len(encoded)<MAX_MANIFEST_BYTES
checks.append({'check':'full-32-shard-merge','status':'PASS','bytes':len(encoded),'expected_streams':len(merged['participants'])})
p=destination/'oversize-manifest.json';p.write_bytes(b' '*(16*1024*1024+1));rejected('file-manifest-16MiB-limit',lambda:load_manifest(p,mapping),'byte budget')
memory=copy.deepcopy(expected);memory.setdefault('attributes',{})['padding']='x'*(16*1024*1024);rejected('memory-manifest-16MiB-limit',lambda:load_manifest(memory,mapping),'byte budget')
large=copy.deepcopy(shards[0]);large.setdefault('attributes',{})['padding']='x'*(4*1024*1024);rejected('rank-shard-4MiB-limit',lambda:merge_manifest_shards(expected,[large],mapping),'byte budget')
p2=destination/'oversize-snapshot.json';p2.write_bytes(b' '*(4*1024*1024+1));rejected('completion-snapshot-4MiB-limit',lambda:attach_completion(expected,p2),'byte budget')
rejected('duplicate-rank',lambda:merge_manifest_shards(expected,[shards[0],shards[0]],mapping),'duplicate|unexpected')
wrong=copy.deepcopy(shards[0]);wrong['capture_id']=str(uuid.uuid4());rejected('conflicting-capture',lambda:merge_manifest_shards(expected,[wrong],mapping),'binding|mismatch')
missing=merge_manifest_shards(expected,shards[:-1],mapping);assert missing['missing_shard_ranks']==[31]
checks.append({'check':'missing-shard-detected','status':'PASS','missing_shard_ranks':missing['missing_shard_ranks']})
manifest=destination/'full-manifest.json';manifest.write_text(json.dumps(merged))
command=[sys.executable,'-m','tilexr_profiling','--mapping',str(mapping),'--manifest',str(manifest),'--output-dir',str(destination/'missing-records-report'),'--artifacts','json']
for rank in range(31):command+=['--records',str(cap/('rank-%d.records.bin'%rank))]
p=subprocess.run(command,env=dict(__import__('os').environ,PYTHONPATH=str(source/'tools/profiling/python')),capture_output=True,timeout=180)
(destination/'missing-records.out').write_bytes(p.stdout);(destination/'missing-records.err').write_bytes(p.stderr)
assert p.returncode==2,(p.returncode,p.stderr.decode(errors='replace')[-1000:])
analysis=json.loads((destination/'missing-records-report/analysis.json').read_text());assert analysis['provenance']['completeness']['missing_stream_count']==48
checks.append({'check':'missing-rank-records-detected','status':'PASS','missing_streams':48,'cli_exit':p.returncode})
result={'tool_revision':revision,'unchanged_product_trees':trees,'checks':checks};(destination/'summary.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))
