import pathlib,json,re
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


R=pathlib.Path('/root/tilexr-build-validation/mxfp8-nosend-504e55e387f4-v1')
f=parse(R/'n2/kernel.disassembly.txt');a=f[0]['ins'];vi=calls(f)
selected=[(pc,x) for pc,x in a if 0xe80<=pc<=0xed0 or 0x1250<=pc<=0x1320]
# Include nearest instructions before each generated VF within Window body.
ctx=[]
for i,(pc,x) in enumerate(a):
 if 0xed0<pc<0x12d0 and x.startswith('VF '):ctx.append([hex(pc),[hex(q)+':'+z for q,z in a[max(0,i-2):i+2]]])
obj={'context':[hex(pc)+':'+x for pc,x in selected],'window_VF_calls':[v for v in vi if 0xeac<int(v['pc'],16)<0x12d0],'VF_contexts':ctx,'no_npu_launch':True}
(R/'nosend-chain-focus.json').write_text(json.dumps(obj,indent=2));t=json.dumps(obj,separators=(',',':'));assert len(t.encode())<3900;print(t)
