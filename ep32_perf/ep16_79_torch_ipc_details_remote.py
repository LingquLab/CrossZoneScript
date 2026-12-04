import pathlib,json,re,os,subprocess
D=pathlib.Path('/root/deepep-build-validation/ep16-host79-ipc-readonly-v1');inventory=json.loads((D/'inventory.json').read_text());root=pathlib.Path('/root/ep8flow/lib/python3.11/site-packages');ex=[]
for name,ranges in [('torch_npu/utils/storage.py',[(69,84)]),('torch_npu/multiprocessing/reductions.py',[(28,73),(103,138)])]:
 p=root/name;ll=p.read_text().splitlines()
 for a,b in ranges:
  for start in range(a,b+1,8):ex.append({'path':str(p),'start_line':start,'lines':ll[start-1:min(start+7,b)]})
allocator=[]
for folder,dirs,files in os.walk(root/'torch_npu/include'):
 for name in files:
  if not name.endswith(('.h','.hpp')):continue
  p=pathlib.Path(folder)/name;ll=p.read_text(errors='replace').splitlines();hits=[{'line':i+1,'text':v[:220]} for i,v in enumerate(ll) if re.search(r'shareIpc|IpcDevPtr|IpcHandle|ShareableHandle|share_npu|expandable.*ipc|IPC.*expand',v,re.I)]
  if hits:allocator.append({'path':str(p),'hits':hits})
text=inventory['topology']['text'];matrix={}
for line in text.splitlines():
 fields=line.split()
 if fields and re.fullmatch(r'NPU\d+',fields[0]) and len(fields)>=17:matrix[int(fields[0][3:])]=fields[1:17]
assert sorted(matrix)==list(range(16));assert all(len(x)==16 for x in matrix.values())
neighbors={i:[j for j,label in enumerate(matrix[i]) if 'UB&' in label] for i in range(16)}
groups=[]
for i in range(16):
 group=sorted([i,*neighbors[i]])
 if group not in groups:groups.append(group)
assert all(neighbors[i]==[j for j in group if j!=i] for group in groups for i in group)
result={'storage_and_reductions':ex,'allocator_headers':allocator,'direct_UB_cliques':groups,'matrix':matrix,'topology_note':'management labels only; these cliques are not automatically the application AB domain or IPC reachability proof','read_only':True,'no_ipc_call_or_device_launch':True};(D/'torch-storage-and-topology.json').write_text(json.dumps(result,indent=2))
brief={'direct_UB_cliques':groups,'cross_clique_labels':sorted(set(matrix[i][j] for i in range(16) for j in range(16) if i!=j and j not in neighbors[i])),'torch_storage_excerpts':[x for x in ex if 103<=x['start_line']<=138],'allocator_headers':[{'path':x['path'],'hits':x['hits'][:6]} for x in allocator[:2]],'evidence':str(D/'torch-storage-and-topology.json'),'topology_note':result['topology_note'],'read_only':True,'no_ipc_call_or_device_launch':True}
t=json.dumps(brief,separators=(',',':'))
while len(t.encode())>3800 and brief['torch_storage_excerpts']:brief['torch_storage_excerpts'].pop();t=json.dumps(brief,separators=(',',':'))
assert len(t.encode())<3900;print(t)
