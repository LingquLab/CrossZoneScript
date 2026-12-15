"""固定 seed 的逐 rank token 置换；保留每个 rank 的完整路由行集合。"""
import collections
import hashlib
import json
import random

BASE_SEED=20261215
MODE='balanced-token-permutation'


def checksum(value):
    return hashlib.sha256(json.dumps(value,separators=(',',':')).encode()).hexdigest()


def balanced_routes(tokens=256):
    assert tokens in (256,512,1024)
    return [[[(route%32)*12+(route//32)%12 for route in range(source*tokens*6+token*6,source*tokens*6+token*6+6)]
        for token in range(tokens)] for source in range(32)]


def shuffled_routes(original):
    tokens=len(original[0])
    assert original==balanced_routes(tokens),'UNEXPECTED_BALANCED_ROUTING'
    shuffled=[]
    metadata=[]
    for rank,table in enumerate(original):
        permutation=list(range(tokens))
        random.Random(BASE_SEED+rank).shuffle(permutation)
        output=[table[index][:] for index in permutation]
        assert sorted(permutation)==list(range(tokens))
        assert collections.Counter(map(tuple,table))==collections.Counter(map(tuple,output))
        assert collections.Counter(expert for row in table for expert in row)==collections.Counter(expert for row in output for expert in row)
        shuffled.append(output)
        metadata.append(dict(rank=rank,seed=BASE_SEED+rank,permutation=permutation,permutation_sha256=checksum(permutation)))
    routes_sha256=checksum(shuffled)
    for row in metadata:
        row.update(mode=MODE,routes_sha256=routes_sha256)
    return shuffled,dict(mode=MODE,base_seed=BASE_SEED,routes_sha256=routes_sha256,ranks=metadata)
