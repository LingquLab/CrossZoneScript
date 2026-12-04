import pathlib,json,re,hashlib
def parse(p):
 fs={};cur=None
 for line in p.read_text().splitlines():
  m=re.match(r'^\s*([0-9a-f]+) <(.+)>:$',line)
  if m:cur=int(m[1],16);fs[cur]={'name':m[2],'ins':[]};continue
  m=re.match(r'\s*([0-9a-f]+):\s+[0-9a-f]+\s+(.+)',line)
  if m and cur is not None:fs[cur]['ins'].append((int(m[1],16),re.sub(r'\s+',' ',re.sub(r'<[^>]*>','',m[2])).strip()))
 return fs

def calls(fs,entry=0):
 vals={};out=[]
 for pc,ins in fs[entry]['ins']:
  op=ins.split()[0];a=[x.strip() for x in ins[len(op):].split(',')];dest=a[0] if a else '';v=None
  try:
   if op=='MOVI':v=int(a[1][1:])
   elif op=='MOVK' and vals.get(dest) is not None:
    shift=int(a[2][1:])*16;v=(vals[dest]&~(65535<<shift))|(int(a[1][1:])<<shift)
   elif op=='MOV':v=pc if a[1]=='PC' else vals.get(a[1])
   elif op.startswith('SHLI'):
    base=vals.get(dest if len(a)==2 else a[1]);v=base<<int(a[-1][1:]) if base is not None else None
   elif op.startswith('ADD.') and vals.get(a[1]) is not None and vals.get(a[2]) is not None:v=vals[a[1]]+vals[a[2]]
   elif op=='VF':
    t=vals.get(dest);name=fs.get(t,{}).get('name','');role=next((k for k in ['ComputeMaxExp','ComputeScale','ComputeFp8Data','VecCopy'] if k in name),'other');out.append({'pc':hex(pc),'target':hex(t) if t is not None else None,'role':role})
  except (IndexError,ValueError):pass
  if dest.startswith('X') and not op.startswith(('ST','CMP','JUMP','SET_FLAG','WAIT_FLAG','PUSH','VF','RLS')):vals[dest]=v
 return out

R=pathlib.Path('/root/tilexr-build-validation/mxfp8-bidir-5401975a34ed-v1');fs=parse(R/'n2/kernel.disassembly.txt');addr=next(k for k,v in fs.items() if v['name']=='tilexr_ep_quant_mte_bidirectional$local');a=fs[addr]['ins'];vi=calls(fs,addr)
old=parse(pathlib.Path('/root/tilexr-build-validation/mxfp8-prefetch-e2ca9a5aace8-v1/n2/kernel.disassembly.txt'));quant=[]
for role in ['ComputeMaxExp','ComputeScale','ComputeFp8Data']:
 b={tuple(x for pc,x in y['ins']) for y in old.values() if role in y['name']};n={tuple(x for pc,x in y['ins']) for y in fs.values() if role in y['name']};assert b and n;quant.append({'role':role,'old_lengths':sorted({len(z) for z in b}),'new_lengths':sorted({len(z) for z in n}),'bodies_equal':b==n,'extra_new_bodies':[list(z) for z in n-b],'missing_old_bodies':[list(z) for z in b-n]})
selected=set();constant=[]
for i,(pc,x) in enumerate(a):
 if re.search(r'#(128|16960|32767|32768|1024)(?:,|$)',x):
  selected.update(range(max(0,i-1),min(len(a),i+3)))
rows=[hex(a[i][0])+':'+a[i][1] for i in sorted(selected)]
back=[hex(pc)+':'+x for pc,x in a if x.startswith(('JUMPI ','JUMPCI ')) and (m:=re.search(r'#(\d+)',x)) and int(m[1])<pc]
obj={'quant_bodies_equal_e2':quant,'gate_and_token_constants':rows,'direct_backedges':back,'no_npu_launch':True};(R/'bidir-gate-loop-constants.json').write_text(json.dumps(obj,indent=2));obj['quant_bodies_equal_e2']=[{k:v for k,v in z.items() if k not in ['extra_new_bodies','missing_old_bodies']} for z in quant];obj['gate_and_token_constants']=rows[:28];obj['direct_backedges']=back[-10:];obj['body_diff_examples']=[{'role':z['role'],'new_first':z['extra_new_bodies'][0][:5] if z['extra_new_bodies'] else [],'old_first':z['missing_old_bodies'][0][:5] if z['missing_old_bodies'] else []} for z in quant if not z['bodies_equal']];t=json.dumps(obj,separators=(',',':'));assert len(t.encode())<3950;print(t)
