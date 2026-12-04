"""维护 native 输入清单与一致哈希；由 capture_deepep_inputs 和 EP16 controller 共用。
Maintain byte-exact native input manifests shared by the DeepEP oracle and TileXR fixture controller.
Each digest frames rank, tensor name, shape/dtype metadata and bytes in an explicit order.
"""
import hashlib
import json
from pathlib import Path
import struct

SCHEMA = 'ep16-deepep-native-inputs/v1'
SPECS = {'indices': ('torch.int32', [32,8], 4),
         'input': ('torch.float8_e4m3fn', [32,3584], 1),
         'scales': ('torch.int32', [32,28], 4),
         'weights': ('torch.float32', [32,8], 4)}


def framed(rank, name, data):
    dtype, shape, width = SPECS[name]
    if len(data) != shape[0] * shape[1] * width:
        raise ValueError('Native tensor byte count: ' + name)
    meta = json.dumps(dict(rank=rank,tensor=name,shape=shape,dtype=dtype,byte_order='little'),
                      sort_keys=True,separators=(',',':')).encode()
    return struct.pack('<Q',len(meta)) + meta + struct.pack('<Q',len(data)) + data


def assemble(directory):
    directory = Path(directory)
    digest = hashlib.sha256()
    files = {name:bytearray() for name in SPECS}
    ranks=[]
    for rank in range(16):
        part=directory/f'rank_{rank:03d}'
        record=json.loads((part/'native-inputs.json').read_text())
        if record['rank']!=rank or record['native_calls']!=1:
            raise ValueError('Missing or repeated native capture')
        for name in sorted(SPECS):
            dtype,shape,width=SPECS[name];item=record['tensors'][name]
            if (item['dtype'],item['shape'],item['bytes'])!=(dtype,shape,shape[0]*shape[1]*width):
                raise ValueError('Native capture metadata mismatch')
            data=(part/(name+'.bin')).read_bytes()
            if hashlib.sha256(data).hexdigest()!=record['tensors'][name]['sha256']:
                raise ValueError('Native capture hash mismatch')
            digest.update(framed(rank,name,data));files[name].extend(data)
        ranks.append(record)
    result=dict(schema=SCHEMA,ep_size=16,bs=32,hidden=3584,topk=8,experts=384,seed=0,
                hash_protocol='rank0..15; tensor name lexical; u64le(meta length), sorted JSON metadata, u64le(byte length), raw little-endian bytes',
                logical_sha256=digest.hexdigest(),ranks=ranks,files={})
    for name,data in files.items():
        path=directory/(name+'.bin');path.write_bytes(data)
        result['files'][name]=dict(path=path.name,bytes=len(data),sha256=hashlib.sha256(data).hexdigest())
    (directory/'manifest.json').write_text(json.dumps(result,indent=2)+'\n')
    return verify(directory)


def verify(directory):
    directory=Path(directory);manifest=json.loads((directory/'manifest.json').read_text())
    if manifest['schema']!=SCHEMA or (manifest['ep_size'],manifest['bs'],manifest['hidden'],manifest['topk'],manifest['experts'],manifest['seed'])!=(16,32,3584,8,384,0):
        raise ValueError('Unsupported logical input contract')
    blobs={}
    for name in SPECS:
        item=manifest['files'][name];data=(directory/item['path']).read_bytes()
        if item['path']!=name+'.bin' or len(data)!=item['bytes'] or hashlib.sha256(data).hexdigest()!=item['sha256']:
            raise ValueError('Immutable logical input file mismatch')
        blobs[name]=data
    if len(manifest['ranks'])!=16:raise ValueError('Native rank count')
    digest=hashlib.sha256()
    for rank in range(16):
        record=manifest['ranks'][rank]
        if record['rank']!=rank or record['native_calls']!=1:raise ValueError('Native rank identity')
        for name in sorted(SPECS):
            dtype,shape,width=SPECS[name];size=shape[0]*shape[1]*width
            item=record['tensors'][name]
            if (item['dtype'],item['shape'],item['bytes'])!=(dtype,shape,size):raise ValueError('Native metadata changed')
            if len(blobs[name])!=16*size:raise ValueError('Global logical input size')
            data=blobs[name][rank*size:(rank+1)*size]
            if hashlib.sha256(data).hexdigest()!=manifest['ranks'][rank]['tensors'][name]['sha256']:
                raise ValueError('Global/rank input mismatch')
            digest.update(framed(rank,name,data))
    if digest.hexdigest()!=manifest['logical_sha256']:raise ValueError('Global logical hash mismatch')
    return manifest
