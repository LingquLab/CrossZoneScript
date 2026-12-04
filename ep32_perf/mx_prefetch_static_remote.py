"""Read-only prefetch codegen evidence, preserving complete assembly locally."""
import pathlib,json,re,collections,hashlib
R=pathlib.Path('/root/tilexr-build-validation/mxfp8-prefetch-e2ca9a5aace8-v1');OLD=pathlib.Path('/root/tilexr-build-validation/mxfp8-input-buffer-dbefa4a4a7e6-v1')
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

def main():
 s=json.loads((R/'result.json').read_text());assert s['status']=='BUILT_NEEDS_ASSEMBLY_REVIEW' and not s['experiment_launched'];build=s['builds'][0];p=R/'n2/kernel.disassembly.txt';assert hashlib.sha256(p.read_bytes()).hexdigest()==build['disassembly_sha256'];fs=parse(p);old=parse(OLD/'n2/kernel.disassembly.txt');items=fs[0]['ins'];vi=calls(fs);oldvi=calls(old)
 starts=[i for i,(pc,x) in enumerate(items) if 'SYS_CNT' in x and all(any(t in op for a,op in items[max(0,i-12):i]) for t in ['BAR.ALL','WAIT_FLAG.MTE2.S','WAIT_FLAG.V.S'])];assert len(starts)==1;first=starts[0];begin=items[first][0];quant=next(x for x in vi if x['role']=='ComputeMaxExp' and int(x['pc'],16)>begin);quantpc=int(quant['pc'],16)
 loads=[{'pc':hex(pc),'instruction':x} for pc,x in items if 'MOV_OUT_TO_UB' in x];new_ev=dict(collections.Counter(x.split()[0] for pc,x in items if re.search(r'SET_FLAG|WAIT_FLAG|BAR\.',x)));old_ev=dict(collections.Counter(x.split()[0] for pc,x in old[0]['ins'] if re.search(r'SET_FLAG|WAIT_FLAG|BAR\.',x)))
 compared=[]
 for role in ['ComputeMaxExp','ComputeScale','ComputeFp8Data']:
  old_bodies={tuple(x for pc,x in f['ins']) for f in old.values() if role in f['name']};new_bodies={tuple(x for pc,x in f['ins']) for f in fs.values() if role in f['name']};compared.append({'role':role,'normalized_instruction_bodies_equal':old_bodies==new_bodies,'old_body_lengths':sorted({len(b) for b in old_bodies}),'new_body_lengths':sorted({len(b) for b in new_bodies})})
 mid=[(pc,x) for pc,x in items if begin<pc<quantpc];selected=set();guard_context=[]
 for i,(pc,x) in enumerate(items):
  if begin<pc<quantpc and x.startswith(('CMP.LT','CMP.EQ','CMP.NE','ADDI')):guard_context.extend([hex(q)+':'+op for q,op in items[max(0,i-2):i+3]])
 guard_context=list(dict.fromkeys(guard_context))
 for i,(pc,x) in enumerate(items):
  if begin<=pc<=quantpc and ('MOV_OUT_TO_UB' in x or ('CMP.LT' in x) or ('GET_BUF' in x or 'RLS_BUF' in x)):selected.update(range(max(0,i-3),min(len(items),i+3)))
 detail={'sha':s['sha'],'window_begin':hex(begin),'first_quant_call':quant,'MTE2_loads':loads,'window_begin_context':[hex(pc)+':'+x for pc,x in items[first-8:first+7]],'prefetch_issue_region_context':[hex(items[i][0])+':'+items[i][1] for i in sorted(selected)],'sender_events':new_ev,'baseline_sender_events':old_ev,'quant_function_comparison':compared,'VF_calls':vi,'no_npu_launch':True,'prefetch_guard_context':guard_context};(R/'prefetch-static-focus.json').write_text(json.dumps(detail,indent=2))
 compact={'sha':s['sha'],'status':'READ_ONLY','window_begin_context':detail['window_begin_context'],'loads':[(x['pc'],x['instruction'].split()[0]) for x in loads],'first_quant_call':quant,'loads_between_begin_and_quant':[(hex(pc),x) for pc,x in mid if 'MOV_OUT_TO_UB' in x],'queue_events_between_begin_and_quant':[(hex(pc),x) for pc,x in mid if 'GET_BUF' in x or 'RLS_BUF' in x],'event_type_count_changes':{k:[old_ev.get(k,0),new_ev.get(k,0)] for k in old_ev.keys()|new_ev.keys() if old_ev.get(k,0)!=new_ev.get(k,0)},'quant_function_comparison':compared,'prefetch_guard_context':guard_context[:22],'no_npu_launch':True};print(json.dumps(compact,separators=(',',':')))
if __name__=='__main__':main()
