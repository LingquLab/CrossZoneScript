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

R=pathlib.Path('/root/tilexr-build-validation/mxfp8-bidir-5401975a34ed-v1');f=parse(R/'n2/kernel.disassembly.txt');o=parse(pathlib.Path('/root/tilexr-build-validation/mxfp8-prefetch-e2ca9a5aace8-v1/n2/kernel.disassembly.txt'));prior={tuple(x for pc,x in y['ins']) for y in o.values() if 'ComputeFp8Data' in y['name']};new={tuple(x for pc,x in y['ins']) for y in f.values() if 'ComputeFp8Data' in y['name']};extra=list(new-prior);assert len(extra)==1;n=extra[0];b=min((z for z in prior if len(z)==len(n)),key=lambda z:sum(x!=y for x,y in zip(z,n)))
a=f[next(k for k,y in f.items() if y['name']=='tilexr_ep_quant_mte_bidirectional$local')]['ins'];params={}
for i,(pc,x) in enumerate(a):
 if pc in [0x2d9c,0x3e24]:params[hex(pc)]=[hex(q)+':'+z for q,z in a[i-15:i+2]]
params={}
for end,regs in [(0x2d9c,['X2','X5','X8','X20']),(0x3e24,['X7','X8','X16','X23'])]:
 ctx={}
 for reg in regs:
  rows=[hex(pc)+':'+x for pc,x in a if pc<end and re.match(r'^(?!ST|CMP|JUMP|SET_FLAG|WAIT_FLAG|PUSH|RLS|VF)[A-Z][^ ]* '+reg+r'(?:,|$)',x)]
  ctx[reg]=rows[-7:]
 params[hex(end)]=ctx
push=[hex(pc)+':'+x for pc,x in a if (0x2cb0<pc<0x2da4 or 0x3d40<pc<0x3e2c) and ('PUSH_PB' in x or 'INSERT' in x or 'MOVI' in x)]
obj={'argument_provenance':params,'push_and_insert':push,'no_npu_launch':True};(R/'fp8-call-binding-focus.json').write_text(json.dumps(obj,indent=2));print(json.dumps(obj,separators=(',',':')))
