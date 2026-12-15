import argparse
import ctypes as ct
from datetime import timedelta
import json
import os
from pathlib import Path
parser=argparse.ArgumentParser()
parser.add_argument('--output',type=Path,required=True)
args=parser.parse_args()
import torch,torch_npu
import torch.distributed as dist
local=int(os.environ['LOCAL_RANK'])
torch.npu.set_device(local)
dist.init_process_group('hccl',timeout=timedelta(seconds=90))
rank=dist.get_rank()
out=args.output/('rank%02d'%rank);out.mkdir(parents=True,exist_ok=False)
try:
    dist.barrier()
    name=dist.group.WORLD._get_backend(torch.device('npu',local)).get_hccl_comm_name(rank)
    class LinkRecord(ct.Structure):
        _fields_=[(n,ct.c_uint32) for n in ['rank','peer','link_index','first_ubmem','layer','hop','src_bw','src_die','dst_bw','dst_die']]+[(n,ct.c_int32) for n in ['src_bw_rc','src_die_rc','dst_bw_rc','dst_die_rc']]
    library=ct.CDLL(str(Path(__file__).resolve().parents[1]/'endpoint_probe.so'))
    library.ep16_read_links.argtypes=[ct.c_char_p,ct.c_uint32,ct.c_uint32,ct.POINTER(LinkRecord),ct.c_uint32]
    library.ep16_read_links.restype=ct.c_int
    array=(LinkRecord*128)()
    count=library.ep16_read_links(name.encode(),rank,16,array,128)
    assert count>0, 'rank graph query failed '+str(count)
    records=[{field:getattr(array[i],field) for field,_ in LinkRecord._fields_} for i in range(count)]
    (out/'summary.json').write_text(json.dumps(records))
    if rank==0:print(json.dumps(dict(rank=rank,links=records)),flush=True)
    dist.barrier()
finally:
    dist.destroy_process_group()
