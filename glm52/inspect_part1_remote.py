# Copyright (c) 2026 TileXR Project.
# Inspect only the user's assigned shard range and auxiliary files before continuing transfers.
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import zlib

owned=json.loads(sys.argv[1])
root=Path('/home/ma-user/work/GLM/models/GLM-5.2-w4a4c8-mxfp4')
body=(root/'deployment-source-manifest.json').read_bytes()
assert hashlib.sha256(body).hexdigest()=='59a7f5081d976ade82d339b288acdd25047c37e8f5406c0266e13efdaf3ce4f3'
all_entries={entry['Path']:entry for entry in json.loads(body)['Data']['Files'] if entry.get('Type')=='blob'}
assert set(owned)<=all_entries.keys()
workers=[]
for proc in Path('/proc').iterdir():
    if not proc.name.isdigit():continue
    try:
        if proc.stat().st_uid!=os.getuid():continue
        args=(proc/'cmdline').read_bytes().split(bytes([0]))
        if b'-c' not in args:continue
        index=args.index(b'-c')+1
        if index>=len(args):continue
        launcher=args[index].decode('utf-8',errors='replace')
        if not launcher.startswith('import base64,zlib;exec('):continue
        match=re.search(r"base64\.b64decode\('([A-Za-z0-9+/=]+)'\)",launcher)
        if not match:continue
        decoder=zlib.decompressobj()
        source=decoder.decompress(base64.b64decode(match.group(1)),65537)
        if decoder.eof and hashlib.sha256(source).hexdigest() in (
            '2a5fcb7d322f7075007c7edd1fd81352870261c9a2e3803c0b54db23215656a4',
            '5eb4d95836b14a3a867dbcf26039b211ef97b56ed19b962a6a0685a92cabfb13'):
            workers.append(int(proc.name))
    except (FileNotFoundError,ProcessLookupError):pass
assert not workers, 'previous receiver still running; wait for cancellation'
existing=[]
partials={}
for name in owned:
    entry=all_entries[name]
    target=root/name
    if target.exists():
        assert target.is_file() and not target.is_symlink() and target.stat().st_size==entry['Size']
        existing.append(name)
    found=[]
    for suffix in ['.ranges5-f0e03742.partial','.ranges6-f0e03742.partial','.part1-8-f0e03742.partial']:
        partial=target.with_name(target.name+suffix)
        if partial.exists() and name not in existing:
            assert suffix!='.part1-8-f0e03742.partial', 'inspect earlier part1 attempt before replay'
            assert partial.is_file() and not partial.is_symlink() and partial.stat().st_size<=entry['Size']
            found.append({'suffix':suffix,'bytes':partial.stat().st_size,'inode':partial.stat().st_ino})
    assert len(found)<=1, 'multiple interrupted prefixes require inspection'
    if found:partials[name]=found[0]
print(json.dumps({'existing':existing,'partials':partials,'matching_previous_receivers':workers,
                  'prior_publication_check':'sizes of previously SHA256-checked atomic publications',
                  'kernel_launch_requested':False}))
