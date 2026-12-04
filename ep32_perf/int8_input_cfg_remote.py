"""Read-only conservative scalar CFG audit. Register JUMP interpretation remains inferred."""
import pathlib,json,re,collections,hashlib
R=pathlib.Path('/root/tilexr-build-validation/int8-input-buffer-a96c87288b36-v1')
def parse(p):
 fs={};cur=None
 for line in p.read_text().splitlines():
  m=re.match(r'^\s*([0-9a-f]+) <(.+)>:$',line)
  if m:cur=int(m[1],16);fs[cur]={'name':m[2],'ins':[]};continue
  m=re.match(r'\s*([0-9a-f]+):\s+[0-9a-f]+\s+(.+)',line)
  if m and cur is not None:fs[cur]['ins'].append((int(m[1],16),re.sub(r'\s+',' ',re.sub(r'<[^>]*>','',m[2])).strip()))
 return fs

def args(x):
 op=x.split()[0];return op,[a.strip() for a in x[len(op):].strip().split(',')]
def imm(x):
 try:return int(x.lstrip('#'),0)
 except ValueError:return None

def local_target(items,i):
 reg=items[i][1].split()[1];value=None
 for pc,x in items[max(0,i-7):i]:
  op,a=args(x)
  if not a or a[0]!=reg:continue
  if op=='MOVI':value=imm(a[1])
  elif op=='MOVK' and value is not None:
   shift=imm(a[2])*16;value=(value&~(65535<<shift))|(imm(a[1])<<shift)
  elif not op.startswith(('ST','CMP','JUMP','SET_FLAG','WAIT_FLAG','PUSH','VF','RLS')):value=None
 if value is None:return None
 # Inferred from consistent branch destinations; not an official ISA assertion.
 if value>=1<<47:value-=1<<48
 return items[i][0]+value*4

def transfer(st,pc,x):
 s=dict(st);op,a=args(x);dest=a[0] if a else '';v=None;handled=False
 def get(a):return imm(a) if a.startswith('#') else s.get(a)
 def put(k,v):
  if v is None:s.pop(k,None)
  else:s[k]=v
 if op.startswith('CMP'):
  left=get(a[0]);right=get(a[1]);v=None
  if not op.startswith('CMPN') and '.f32' not in op and left is not None and right is not None:
   if '.EQ.' in op:v=int(left==right)
   elif '.NE.' in op:v=int(left!=right)
   elif '.LT.' in op:v=int(left<right)
   elif '.GT.' in op:v=int(left>right)
  put('CF',v);return s
 if op=='MOVI':v=imm(a[1]);handled=True
 elif op=='MOVK':
  old=s.get(dest)
  if old is not None:shift=imm(a[2])*16;v=(old&~(65535<<shift))|(imm(a[1])<<shift)
  handled=True
 elif op=='MOV':v=pc if a[1]=='PC' else s.get('CF' if a[1]=='CONDITION_FLAG' else a[1]);handled=True
 elif op in ('ADDI','SUBI','MULI') or op.startswith(('ADD.','SUB.','MUL.','AND.','OR.')):
  q=get(a[1]);w=get(a[2]);handled=True
  if q is not None and w is not None:
   if op.startswith('ADD'):v=q+w
   elif op.startswith('SUB'):v=q-w
   elif op.startswith('MUL'):v=q*w
   elif op.startswith('AND'):v=q&w
   elif op.startswith('OR'):v=q|w
 elif op.startswith(('SHLI','SHRI')):
  q=get(dest if len(a)==2 else a[1]);w=get(a[-1]);handled=True
  if q is not None and w is not None:v=q<<w if op.startswith('SHLI') else (q&((1<<64)-1))>>w
 elif op.startswith(('ZEROEXT','SIGNEXT')):
  q=get(a[1]);handled=True
  if q is not None:
   bits=8 if op.endswith('u8') else 32;v=q&((1<<bits)-1)
   if op.startswith('SIGNEXT') and v>=1<<(bits-1):v-=1<<bits
 elif op.startswith('NEG.'):
  q=get(a[1]);v=-q if q is not None else None;handled=True
 elif op=='INSERT':
  old=get(dest);q=get(a[1]);lo=imm(a[2]);hi=imm(a[3]);handled=True
  if old is not None and q is not None and lo==0 and hi==31:v=(old&~0xffffffff)|(q&0xffffffff)
 elif op.startswith(('ST_IO.','STI_IO.')):
  if len(a)>=3 and a[1]=='[X30]':put('frame'+a[2],get(a[0]))
  return s
 elif op.startswith('LD_IO.'):
  if len(a)>=3 and a[1]=='[X30]':v=s.get('frame'+a[2])
  handled=True
 if dest=='CONDITION_FLAG' and op=='MOV':put('CF',v);return s
 if dest.startswith('X') and not op.startswith(('ST','CMP','JUMP','SET_FLAG','WAIT_FLAG','PUSH','VF','RLS','DCCI','DC_PRELOAD')):put(dest,v if handled else None)
 if op.startswith('LDP') and len(a)>1:put(a[1],None)
 return s

def cfg_query(items,start,target,forbidden,mode=5,liveins=None):
 by=dict(items);nxt={items[i][0]:items[i+1][0] for i in range(len(items)-1)};index={pc:i for i,(pc,x) in enumerate(items)}
 states={start:{'X5':mode,**(liveins or {})}};todo=collections.deque([start]);unresolved=set();pred={};edges=set();iterations=0
 while todo:
  pc=todo.popleft();iterations+=1
  if iterations>100000:return {'status':'unresolved_budget','steps':iterations}
  if pc==target:
   path=[pc];seen=set()
   while path[-1] in pred and path[-1] not in seen:seen.add(path[-1]);path.append(pred[path[-1]])
   return {'status':'path_without_gate','path':[hex(p) for p in reversed(path[-70:])],'steps':iterations,'unresolved_indirect_pcs':[hex(x) for x in sorted(unresolved)]}
  if pc in forbidden or pc not in by:continue
  st=transfer(states[pc],pc,by[pc]);op,a=args(by[pc]);targets=[]
  if op=='JUMPI':targets=[imm(a[0])]
  elif op=='JUMPCI':
   flag=st.get('CF')
   if flag is None or flag!=0:targets.append(imm(a[0]))
   if flag is None or flag==0:targets.append(nxt.get(pc))
  elif op=='JUMP':
   dest=local_target(items,index[pc])
   if dest is None:unresolved.add(pc)
   else:targets=[dest]
  elif op!='END':targets=[nxt.get(pc)]
  for q in targets:
   if q not in by:continue
   edges.add((pc,q))
   if q not in states:states[q]=dict(st);pred[q]=pc;todo.append(q)
   else:
    joined={k:v for k,v in states[q].items() if k in st and st[k]==v}
    if joined!=states[q]:states[q]=joined;todo.append(q)
 return {'status':'gate_dominates_cycle_under_inferred_CFG' if not unresolved else 'unresolved_indirect_control','steps':iterations,'reachable_nodes':len(states),'unresolved_indirect_pcs':[hex(x) for x in sorted(unresolved)],'cfg_edges':[[hex(a),hex(b)] for a,b in sorted(edges)]}

def main():
 s=json.loads((R/'result.json').read_text());assert s['status']=='BUILT_NEEDS_ASSEMBLY_REVIEW' and not s['experiment_launched'];details=[];brief=[]
 for build in s['builds']:
  n=build['input_buffers'];p=R/('n'+str(n))/'kernel.disassembly.txt';assert hashlib.sha256(p.read_bytes()).hexdigest()==build['disassembly_sha256'];fs=parse(p);items=fs[0]['ins'];vals={};calls=[]
  for pc,x in items:
   op,a=args(x)
   if op=='VF':
    dest=vals.get(a[0]);name=fs.get(dest,{}).get('name','');role='smooth' if 'SmoothMulAbsMaxStore' in name else 'narrow' if 'CastIntrinsics' in name else 'pack' if 'VecCopy' in name else 'other';calls.append({'pc':pc,'target':dest,'role':role})
   vals=transfer(vals,pc,x)
  smooth=next(c for c in calls if c['role']=='smooth');narrow=next(c for c in calls if c['role']=='narrow');gate=next(pc for pc,x in items if pc>smooth['pc'] and 'WAIT_FLAG.V.S' in x);load=max(pc for pc,x in items if pc<smooth['pc'] and 'MOV_OUT_TO_UB_ALIGN_V2.b32' in x)
  packs={c['pc'] for c in calls if c['role']=='pack' and c['target'] in fs and any('SMEM_BAR.VST_VLD' in x for _,x in fs[c['target']]['ins'])}
  idx={pc:i for i,(pc,x) in enumerate(items)}
  first_counter=next(pc for pc,x in items if 'SYS_CNT' in x)
  compare=next((pc,x) for pc,x in items if first_counter<pc<smooth['pc'] and x.startswith('CMP.GT.u64'))
  _,compare_args=args(compare[1]);lhs,limitreg=compare_args
  zeropc,zero=next((pc,x) for pc,x in reversed(items[:idx[compare[0]]]) if x.startswith('ZEROEXT.u32 '+lhs+', '))
  modereg=args(zero)[1][1]
  mode_def=next((pc,x) for pc,x in items if pc<load and x=='SUBI '+modereg+', X5, #4')
  limit_def=next((pc,x) for pc,x in reversed(items[:idx[load]]) if x.startswith('MOVI '+limitreg+', '))
  assert limit_def[1]=='MOVI '+limitreg+', #1'
  def writes(x,reg):
   op,a=args(x)
   return bool(a and (a[0]==reg or (op.startswith('LDP') and len(a)>1 and a[1]==reg)) and not op.startswith(('ST','CMP','JUMP','SET_FLAG','WAIT_FLAG','PUSH','VF','RLS')))
  assert not any(writes(x,modereg) for pc,x in items if mode_def[0]<pc<load)
  assert not any(writes(x,limitreg) for pc,x in items if limit_def[0]<pc<load)
  liveins={modereg:1,limitreg:1}
  coeff=cfg_query(items,items[idx[load]+1][0],load,{gate},liveins=liveins)
  # Additional evidence only: no automatic safety inference from this query.
  narrow_to_next=cfg_query(items,items[idx[narrow['pc']]+1][0],smooth['pc'],packs)
  contexts={}
  for label,c in [('smooth',smooth),('narrow',narrow)]:
   i=idx[c['pc']];contexts[label+'_call']=[hex(pc)+':'+x for pc,x in items[max(0,i-20):i+5]];contexts[label+'_VF']=[hex(pc)+':'+x for pc,x in fs[c['target']]['ins']]
  detail={'input_buffers':n,'half_alias':'owned input tensor; source a96, no fp32 alias','Smooth_load_pc':hex(load),'Smooth_VF_call_pc':hex(smooth['pc']),'max_VS_wait_pc':hex(gate),'narrow_VF_call_pc':hex(narrow['pc']),'dispatch_liveins':{'values':liveins,'mode_definition':hex(mode_def[0])+':'+mode_def[1],'limit_definition':hex(limit_def[0])+':'+limit_def[1],'window_mode':5,'logical_mode':1},'coeff_cycle_query':coeff,'narrow_to_next_query':narrow_to_next,'jump_register_interpretation':'inferred: PC + sign_extend48(register_words)*4; not claimed official A5 ISA contract','contexts':contexts,'queue_events':[{'pc':hex(pc),'instruction':x} for pc,x in items if 'GET_BUF' in x or 'RLS_BUF' in x]};details.append(detail)
  brief.append({k:detail[k] for k in ['input_buffers','Smooth_load_pc','Smooth_VF_call_pc','max_VS_wait_pc','narrow_VF_call_pc','dispatch_liveins']})
  brief[-1].update(coeff_query={k:v for k,v in coeff.items() if k!='cfg_edges'},narrow_to_next_query={k:v for k,v in narrow_to_next.items() if k!='cfg_edges'})
 (R/'cfg-liveness-analysis-constrained.json').write_text(json.dumps(details,indent=2));result={'sha':s['sha'],'status':'READ_ONLY_ANALYSIS_NOT_NPU_RELEASE','variants':brief,'no_npu_launch':True,'jump_semantics':'inferred'};text=json.dumps(result,separators=(',',':'))
 if len(text.encode())>3500:
  for b in brief:
   for key in ['coeff_query','narrow_to_next_query']:
    if 'path' in b[key]:b[key]['path']=b[key]['path'][-16:];b[key]['full_path_retained_green']=True
  text=json.dumps(result,separators=(',',':'))
 print(text)
if __name__=='__main__':main()
