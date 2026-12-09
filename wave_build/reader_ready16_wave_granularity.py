"""Eager-only diagnostic ring export; no payload export."""
import ctypes,json,os,struct
from pathlib import Path
from instrument_wave_p3_gate0 import HEADER,FIELDS,WORDS,BYTES,EPOCHS

def save_profile(torch,adapter,args,rank):
 torch.npu.synchronize();plan=adapter.wave.plan;config=struct.unpack('<24I',plan.config)
 assert config[0] in (4,5) and config[4]==256 and config[6] in (16,32)
 base=adapter.expert.data_ptr()-plan.required_bytes;control=plan.required_bytes-2*(1<<20)
 size=EPOCHS*56*BYTES;assert size<=512*1024
 lib=ctypes.CDLL(str(Path(os.environ['ASCEND_HOME_PATH'])/'lib64/libascendcl.so'))
 copy=lib.aclrtMemcpy;copy.argtypes=[ctypes.c_void_p,ctypes.c_size_t,ctypes.c_void_p,ctypes.c_size_t,ctypes.c_int];copy.restype=ctypes.c_int
 buffer=ctypes.create_string_buffer(size);assert copy(buffer,size,ctypes.c_void_p(base+control+1536*1024),size,2)==0
 records=[]
 for slot in range(EPOCHS):
  for core in range(56):
   row=list(struct.unpack_from('<400Q',buffer.raw,(slot*56+core)*BYTES))
   assert row[0]>0 and row[0]%EPOCHS==slot and row[1]==rank and row[2]==core and row[4]<=row[5]
   records.append(row)
 epochs=sorted({r[0] for r in records});assert len(epochs)==EPOCHS and epochs==list(range(epochs[0],epochs[0]+EPOCHS))
 result=dict(schema=6,rank=rank,bs=args.num_tokens,wave_tokens=args.wave_tokens,header=HEADER,fields=FIELDS,epochs=epochs,records=records,cycles_per_second=1000000000,allocated_jettys=adapter.wave._prepared.allocated_jettys,active_jettys=adapter.wave._prepared.active_jettys)
 (Path(args.output)/('rank-'+str(rank))/'bs-256-wave-p3-gate0-profile.json').write_text(json.dumps(result,separators=(',',':')))
