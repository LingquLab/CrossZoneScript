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
rows=[hex(pc)+':'+x for pc,x in a if 0x4240<=pc<=0x4330]
logs=[];regs=[]
for folder in ['/root/ascend/log/debug/plog','/root/ascend/log/plog']:
 d=pathlib.Path(folder)
 if not d.exists():continue
 for p in d.glob('*1647294*'):
  if not p.is_file():continue
  logs.append({'path':str(p),'bytes':p.stat().st_size})
  with p.open('rb') as f:
   f.seek(max(0,p.stat().st_size-4*1024*1024));text=f.read().decode(errors='replace')
  for line in text.splitlines():
   if re.search(r'\b[XxRr](?:[0-9]|[12][0-9]|3[01])\s*[:=]\s*(?:0x)?[0-9a-fA-F]{4,}',line):regs.append(line[:350])
o={'pc':'0x430c','exact_instruction':dict(a).get(0x430c),'loop_context':rows,'existing_pid_plogs':logs,'readable_register_lines':regs[:4],'actual_flag_values':None,'no_new_probe_or_launch':True};(R/'failure-430c-first-focus.json').write_text(json.dumps(o,indent=2));t=json.dumps(o,separators=(',',':'));assert len(t.encode())<3950;print(t)
