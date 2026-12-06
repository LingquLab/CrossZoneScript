import ast,pathlib,random,math,json,hashlib,sys,unittest
r=pathlib.Path('ep32_perf');sys.path.insert(0,str(r/'resources'));from c939_matrix_inputs import *
tree=ast.parse((r/'resources/c939-full9/test_ep_low_latency.py').read_text());ns=dict(random=random,math=math,BALANCED_ROUTE_SEED=20261014)
nodes=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in ['make_routes','make_random_expert_indices']];exec(compile(ast.Module(body=nodes,type_ignores=[]),'actual-ST-route-functions','exec'),ns)
manifest={}
for batch,mode in ORDER:
 routes=ns['make_routes'](16,batch,8,384,0,'normal');hashes=[]
 for rank in range(16):
  d=expected(rank,batch,mode,routes);sc=specs(batch,mode);hashes.append(hashlib.sha256(b''.join(frame(rank,n,d[n],sc[n]) for n in sorted(sc))).hexdigest())
 manifest[str(batch)+'-'+mode]=dict(rank_hashes=hashes,aggregate_native_sha256=hashlib.sha256(''.join(hashes).encode()).hexdigest(),route_sha256=ROUTES[batch],table_sha256=TABLES.get(mode))
(r/'resources/c939_matrix_expected.json').write_text(json.dumps(manifest,indent=2)+'\n')
# Validate the actual driver launch expression and its mode-specific edits for all nine cells.
remote=ast.parse((r/'c939_full9_remote.py').read_text());args_node=next(n for n in remote.body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='args' for t in n.targets))
idx=remote.body.index(args_node)
for batch,mode in ORDER:
 e=dict(build={'python':'/python'},R=pathlib.PurePosixPath('/matrix'),testdir=pathlib.PurePosixPath('/tests'),master=1,shmem=2,B=batch,MODE=mode,output='/outputs',name='test',D=pathlib.PurePosixPath('/group'))
 exec(compile(ast.Module(body=remote.body[idx:idx+3],type_ignores=[]),'actual-launch','exec'),e);args=e['args']
 assert args[args.index('--num-tokens')+1]==str(batch) and args[args.index('--dtype')+1]==('fp8' if mode=='mxfp8' else 'bf16')
 assert ('--smooth' not in args) if mode=='mxfp8' else args[args.index('--smooth')+1]==mode
 for key,value in {'--seed':'0','--route':'normal','--fp8-scale-dtype':'int32','--correctness-repeats':'3','--clock-align-interval-us':'200','--clock-align-lead-us':'2000000','--num-iters':'100','--perf-tail':'50','--clock-align-replays':'1','--clock-align-graph-exp-prefix':'100','--warmup':'10'}.items():assert args[args.index(key)+1]==value
 assert '--skip-perf-test' not in args
assert len(set(manifest['32-'+m]['aggregate_native_sha256'] for m in ['mxfp8','shared','expert']))==3
assert hashlib.sha256(table('shared')).hexdigest()==TABLES['shared'] and hashlib.sha256(table('expert')).hexdigest()==TABLES['expert']
routes=ns['make_routes'](16,32,8,384,0,'normal');routes[0][0][0]+=1
try:expected(0,32,'mxfp8',routes)
except AssertionError:pass
else:raise AssertionError('wrong route accepted')
try:specs(32,'bad');expected(0,32,'bad',routes)
except AssertionError:pass
else:raise AssertionError('wrong mode accepted')
print('CPU PASS: nine actual ST route hashes +16rank native byte manifests/mode; nine actual remote argv cells; distinct typed hashes; fixed tables; wrongroute/mode rejected')
