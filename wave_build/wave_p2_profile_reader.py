"""Copy the private diagnostic ring after graph completion; never read payloads."""
import ctypes,json,os,struct
from pathlib import Path
from instrument_wave_p2_profile import FIELDS,RECORD_BYTES

def save_profile(torch,adapter,args,rank):
    torch.npu.synchronize()
    plan=adapter.wave.plan;config=struct.unpack('<24I',plan.config)
    assert config[0]==3 and config[4]==256 and len(FIELDS)==48
    base=adapter.expert.data_ptr()-plan.required_bytes
    control=plan.required_bytes-2*(1<<20)
    size=16*56*RECORD_BYTES
    assert 1536*1024+size<=2*(1<<20)
    lib=ctypes.CDLL(str(Path(os.environ['ASCEND_HOME_PATH'])/'lib64/libascendcl.so'))
    copy=lib.aclrtMemcpy;copy.argtypes=[ctypes.c_void_p,ctypes.c_size_t,ctypes.c_void_p,ctypes.c_size_t,ctypes.c_int];copy.restype=ctypes.c_int
    buffer=ctypes.create_string_buffer(size)
    assert copy(buffer,size,ctypes.c_void_p(base+control+1536*1024),size,2)==0
    records=[]
    for slot in range(16):
        for core in range(56):
            values=struct.unpack_from('<48Q',buffer.raw,(slot*56+core)*RECORD_BYTES)
            assert values[0]>0 and values[0]%16==slot and values[1]==rank and values[2]==core and values[3]==config[1]
            assert values[4]<=values[5]<=values[6]<=values[7]
            records.append(list(values))
    epochs=sorted({r[0] for r in records})
    assert len(epochs)==16 and epochs==list(range(epochs[0],epochs[0]+16))
    result=dict(schema=2,rank=rank,topology=args.combine_version,bs=256,fm=args.wave_fm,wave_tokens=args.wave_tokens,clos_owners=args.wave_clos_owners,send_cores=config[8],fields=list(FIELDS),cycles_per_second=1000000000,epochs=epochs,records=records,allocated_jettys=adapter.wave._prepared.allocated_jettys,active_jettys=adapter.wave._prepared.active_jettys,accounting='Inclusive scalar-clock intervals; async issue intervals are not DMA/vector execution times; concurrent cores and child intervals must not be added.')
    dest=Path(args.output)/('rank-'+str(rank))/'bs-256-wave-p2-stage-profile.json'
    dest.write_text(json.dumps(result,separators=(',',':')))
