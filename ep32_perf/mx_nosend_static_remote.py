import pathlib,json,re,hashlib,collections
R=pathlib.Path('/root/tilexr-build-validation/mxfp8-nosend-504e55e387f4-v1')
O=pathlib.Path('/root/tilexr-build-validation/mxfp8-prefetch-e2ca9a5aace8-v1')
def parse(p):
 fs={};cur=None
 for line in p.read_text().splitlines():
  m=re.match(r'^\s*([0-9a-f]+) <(.+)>:$',line)
  if m:cur=int(m[1],16);fs[cur]={'name':m[2],'ins':[]};continue
  m=re.match(r'\s*([0-9a-f]+):\s+[0-9a-f]+\s+(.+)',line)
  if m and cur is not None:fs[cur]['ins'].append((int(m[1],16),re.sub(r'\s+',' ',re.sub(r'<[^>]*>','',m[2])).strip()))
 return fs
s=json.loads((R/'result.json').read_text());assert not s['experiment_launched'] and s['status']=='BUILT_NEEDS_ASSEMBLY_REVIEW'
p=R/'n2/kernel.disassembly.txt';assert hashlib.sha256(p.read_bytes()).hexdigest()==s['builds'][0]['disassembly_sha256']
f=parse(p);old=parse(O/'n2/kernel.disassembly.txt');a=f[0]['ins'];comp=[]
for role in ['ComputeMaxExp','ComputeScale','ComputeFp8Data']:
 b={tuple(x for pc,x in v['ins']) for v in old.values() if role in v['name']};n={tuple(x for pc,x in v['ins']) for v in f.values() if role in v['name']};assert b and b==n;comp.append([role,sorted({len(x) for x in n}),True])
focus={};brief=[]
for i,(pc,x) in enumerate(a):
 if 'MOV_UB_TO_OUT' in x or 'SYS_CNT' in x:
  ctx=[hex(q)+':'+op for q,op in a[max(0,i-8):i+5]];focus[hex(pc)]=ctx
  if 'MOV_UB_TO_OUT' in x:brief.append({'pc':hex(pc),'context':ctx})
events=collections.Counter(x.split()[0] for pc,x in a if re.search(r'SET_FLAG|WAIT_FLAG|BAR\.',x));back=[(hex(pc),x) for pc,x in a if x.startswith(('JUMPI ','JUMPCI ')) and (m:=re.search(r'#(\d+)',x)) and int(m[1])<pc]
obj={'sha':s['sha'],'quant_bodies_equal_e2':comp,'all_counter_dma_contexts':focus,'sender_events':dict(events),'direct_backedges':back,'no_npu_launch':True};(R/'nosend-static-inventory.json').write_text(json.dumps(obj,indent=2))
# Return one small assembly batch; complete evidence stays local.
out={'status':'READ_ONLY_NOT_RELEASE','quant_bodies_equal_e2':comp,'dma_sites':brief,'counter_pcs':[hex(pc) for pc,x in a if 'SYS_CNT' in x],'direct_backedges':back[-8:],'no_npu_launch':True}
encoded=json.dumps(out,separators=(',',':'));assert len(encoded.encode())<3900;print(encoded)
