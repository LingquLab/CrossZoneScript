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

R=pathlib.Path('/root/tilexr-build-validation/mxfp8-nopack-380776eb914b-v1');a=parse(R/'n2/kernel.disassembly.txt')[0]['ins'];d=json.loads((R/'nopack-static-focus.json').read_text())
rows=[hex(pc)+':'+x for pc,x in a if 0xfcc<=pc<=0xfec or 0xe88<=pc<=0xeb0 or (pc<0xe40 and (x.startswith(('SUBI X2,','MOVI X8,','MOVI X14,','MOVI X27,','MOVI X19,'))))]
loads=[]
for i,(pc,x) in enumerate(a):
 if 0xe88<pc<0x1028 and 'MOV_OUT_TO_UB' in x:loads.append([hex(pc),[hex(q)+':'+z for q,z in a[max(0,i-3):i+2]]])
print(json.dumps({'mode_and_token_init':rows,'input_copy_sites':loads,'end_full':d['end_context'],'no_npu_launch':True},separators=(',',':')))
