# Copyright (c) 2026 TileXR Project.
# Reconcile the cancelled uploader without modifying checkpoints or partial files.
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import zlib

MODEL=Path('/home/ma-user/work/GLM/models/GLM-5.2-w4a4c8-mxfp4')
MANIFEST_SHA='59a7f5081d976ade82d339b288acdd25047c37e8f5406c0266e13efdaf3ce4f3'
RECEIVER_SHA='2a5fcb7d322f7075007c7edd1fd81352870261c9a2e3803c0b54db23215656a4'
names=json.loads(sys.argv[1])
body=(MODEL/'deployment-source-manifest.json').read_bytes()
assert hashlib.sha256(body).hexdigest()==MANIFEST_SHA
entries={e['Path']:e for e in json.loads(body)['Data']['Files'] if e.get('Type')=='blob'}
assert set(names)<=entries.keys()
workers=[]
for path in Path('/proc').iterdir():
    if not path.name.isdigit():continue
    try:
        if path.stat().st_uid!=os.getuid():continue
        args=(path/'cmdline').read_bytes().split(bytes([0]))
        if b'-c' not in args:continue
        index=args.index(b'-c')+1
        if index>=len(args):continue
        launcher=args[index].decode('utf-8',errors='replace')
        if not launcher.startswith('import base64,zlib;exec('):continue
        match=re.search(r"base64\.b64decode\('([A-Za-z0-9+/=]+)'\)",launcher)
        if not match:continue
        decoder=zlib.decompressobj()
        source=decoder.decompress(base64.b64decode(match.group(1)),65537)
        if decoder.eof and hashlib.sha256(source).hexdigest()==RECEIVER_SHA:
            workers.append(int(path.name))
    except (FileNotFoundError,ProcessLookupError):pass
assert not workers, 'previous upload receiver is still running'

def inspect(path,entry,*,hash_prefix=False):
    if not path.exists():return {'exists':False}
    assert path.is_file() and not path.is_symlink()
    before=path.stat()
    assert 0<=before.st_size<=entry['Size']
    result={'exists':True,'bytes':before.st_size,'inode':before.st_ino}
    if hash_prefix or before.st_size==entry['Size']:
        digest=hashlib.sha256()
        count=0
        with path.open('rb') as handle:
            for block in iter(lambda:handle.read(8388608),b''):
                count+=len(block)
                assert count<=entry['Size']
                digest.update(block)
        after=path.stat()
        assert (before.st_ino,before.st_size,before.st_mtime_ns)==(after.st_ino,after.st_size,after.st_mtime_ns)
        assert count==before.st_size
        result['sha256']=digest.hexdigest()
        result['complete_manifest_match']=count==entry['Size'] and digest.hexdigest()==entry['Sha256'].lower()
    return result

catalog=[]
for name,entry in entries.items():
    path=MODEL/name
    if path.exists():
        assert path.is_file() and not path.is_symlink() and path.stat().st_size==entry['Size']
        catalog.append(name)
artifacts=[]
for name in names:
    entry=entries[name]
    target=MODEL/name
    artifacts.append({'name':name,'target':inspect(target,entry),
                      'partial':inspect(target.with_name(target.name+'.ranges5-f0e03742.partial'),entry,hash_prefix=True)})
report={'read_only':True,'kernel_launch_requested':False,'matching_upload_receivers':workers,
        'manifest_sha256':MANIFEST_SHA,'catalog_names':catalog,'catalog_count':len(catalog),
        'catalog_bytes':sum(entries[name]['Size'] for name in catalog),
        'catalog_check':'sizes only for prior verified publications; hashes computed for interrupted artifacts',
        'artifacts':artifacts,'boot_sha256':hashlib.sha256(Path('/proc/sys/kernel/random/boot_id').read_bytes()).hexdigest()}
print(json.dumps(report))
