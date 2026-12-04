import pathlib,json,re,hashlib
def parse(p):
 fs={};cur=None
 for line in p.read_text().splitlines():
  m=re.match(r'^\s*([0-9a-f]+) <(.+)>:$',line)
  if m:cur=int(m[1],16);fs[cur]={'name':m[2],'ins':[]};continue
  m=re.match(r'\s*([0-9a-f]+):\s+[0-9a-f]+\s+(.+)',line)
  if m and cur is not None:fs[cur]['ins'].append((int(m[1],16),re.sub(r'\s+',' ',re.sub(r'<[^>]*>','',m[2])).strip()))
 return fs

def calls(fs):
 vals={};out=[]
 for pc,ins in fs[0]['ins']:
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

R=pathlib.Path('/root/tilexr-build-validation/mxfp8-nopack-380776eb914b-v1');O=pathlib.Path('/root/tilexr-build-validation/mxfp8-nosend-504e55e387f4-v1')
s=json.loads((R/'result.json').read_text());assert s['status']=='BUILT_NEEDS_ASSEMBLY_REVIEW' and not s['experiment_launched']
p=R/'n2/kernel.disassembly.txt';assert hashlib.sha256(p.read_bytes()).hexdigest()==s['builds'][0]['disassembly_sha256'];f=parse(p);o=parse(O/'n2/kernel.disassembly.txt');a=f[0]['ins'];v=calls(f)
comp=[]
for role in ['ComputeMaxExp','ComputeScale','ComputeFp8Data']:
 b={tuple(x for pc,x in y['ins']) for y in o.values() if role in y['name']};n={tuple(x for pc,x in y['ins']) for y in f.values() if role in y['name']};assert b and b==n;comp.append([role,sorted({len(z) for z in n}),True])
starts=[i for i,(pc,x) in enumerate(a) if 'SYS_CNT' in x and all(any(t in op for q,op in a[max(0,i-12):i]) for t in ['BAR.ALL','WAIT_FLAG.MTE2.S','WAIT_FLAG.V.S'])];assert len(starts)==1;bi=starts[0];begin=a[bi][0];quant=next(x for x in v if x['role']=='ComputeMaxExp' and int(x['pc'],16)>begin);qp=int(quant['pc'],16)
endidx=next(i for i,(pc,x) in enumerate(a) if pc>qp and 'SYS_CNT' in x and any('WAIT_FLAG.MTE3.S' in z for q,z in a[max(0,i-3):i]));end=a[endidx][0]
ctx={}
for i,(pc,x) in enumerate(a):
 if 'MOV_UB_TO_OUT' in x or (begin-180<pc<end and (x.startswith('JUMP ') or 'SET_FLAG_V.MTE3' in x or 'SET_FLAG.MTE3.V' in x)):
  ctx[hex(pc)]=[hex(q)+':'+z for q,z in a[max(0,i-4):i+4]]
obj={'sha':s['sha'],'begin':hex(begin),'end':hex(end),'begin_context':[hex(q)+':'+z for q,z in a[bi-8:bi+5]],'end_context':[hex(q)+':'+z for q,z in a[endidx-25:endidx+5]],'window_VFs':[x for x in v if begin<int(x['pc'],16)<end],'quant_bodies_equal_504e':comp,'selected_contexts':ctx,'main_events':[[hex(pc),x] for pc,x in a if begin-180<pc<end and 'FLAG' in x],'no_npu_launch':True};(R/'nopack-static-focus.json').write_text(json.dumps(obj,indent=2))
brief={'begin':hex(begin),'end':hex(end),'quant_bodies_equal_504e':comp,'window_VFs':obj['window_VFs'],'selected_contexts':{k:z[1:7] for k,z in list(ctx.items())[:8]},'total_contexts':len(ctx),'no_npu_launch':True};t=json.dumps(brief,separators=(',',':'));assert len(t.encode())<3900;print(t)
