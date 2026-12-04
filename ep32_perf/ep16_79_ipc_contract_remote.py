import pathlib,json,re
R=pathlib.Path('/home/c00950756/CANN-9.3.0-B070/cann-9.3.0');D=pathlib.Path('/root/deepep-build-validation/ep16-host79-ipc-readonly-v1');saved=json.loads((D/'inventory.json').read_text());p=R/'x86_64-linux/include/acl/acl_rt.h';ll=p.read_text().splitlines();ex=[]
for symbol in ['aclrtMemExportToShareableHandle(', 'aclrtMemImportFromShareableHandle(', 'aclrtMemSetPidToShareableHandle(', 'aclrtIpcMemGetExportKey(', 'aclrtIpcMemSetImportPid(', 'aclrtIpcMemGetImportKey(']:
 for i,line in enumerate(ll):
  if symbol in line:
   a=max(0,i-6);ex.append({'path':str(p),'start_line':a+1,'lines':ll[a:i+2]});break
python=[]
for row in saved['python']:
 if any(re.search(r'_share_npu_|_new_shared_npu|rebuild_npu|reduce_tensor|ipc_handle',x['text'],re.I) for x in row['hits']):python.append(row)
topo=saved['topology']['text'];result={'cann_root':str(R),'acl_contract':ex,'ipc_header_symbols':[{ 'path':row['path'],'hits':row['hits']} for row in saved['headers'] if any('Ipc' in h['text'] or 'Shareable' in h['text'] for h in row['hits'])],'torch_ipc_paths':python,'topology':topo,'read_only':True,'no_ipc_call_or_device_launch':True};(D/'contract.json').write_text(json.dumps(result,indent=2))
brief={'acl_contract':ex[:3],'torch_ipc_paths':[{'path':x['path'],'hits':x['hits'][:5]} for x in python[:2]],'topology':topo[:1600],'evidence':str(D/'contract.json'),'read_only':True,'no_ipc_call_or_device_launch':True}
t=json.dumps(brief,separators=(',',':'))
while len(t.encode())>3800 and brief['acl_contract']:brief['acl_contract'].pop();t=json.dumps(brief,separators=(',',':'))
assert len(t.encode())<3900;print(t)
