# Copyright (c) 2026 TileXR Project.
# Read publication counts and confirm that the cancelled upload receiver is absent.
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import zlib

root=Path('/home/ma-user/work/GLM/models/GLM-5.2-w4a4c8-mxfp4')
body=(root/'deployment-source-manifest.json').read_bytes()
assert hashlib.sha256(body).hexdigest()=='59a7f5081d976ade82d339b288acdd25047c37e8f5406c0266e13efdaf3ce4f3'
entries=[e for e in json.loads(body)['Data']['Files'] if e.get('Type')=='blob']
complete=[]
main=[]
auxiliary=[]
partials=[]
for entry in entries:
    path=root/entry['Path']
    if path.exists():
        assert path.is_file() and not path.is_symlink() and path.stat().st_size==entry['Size']
        complete.append(entry['Path'])
        match=re.fullmatch(r'quant_model_weights-(\d{5})-of-00099\.safetensors',entry['Path'])
        if match:main.append(int(match.group(1)))
        else:auxiliary.append(entry['Path'])
    for suffix in ['.ranges5-f0e03742.partial','.ranges6-f0e03742.partial']:
        partial=path.with_name(path.name+suffix)
        if partial.exists():
            assert partial.is_file() and not partial.is_symlink()
            partials.append({'name':entry['Path'],'suffix':suffix,'bytes':partial.stat().st_size,
                             'inode':partial.stat().st_ino})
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
        if not decoder.eof:continue
        digest=hashlib.sha256(source).hexdigest()
        if digest in ['2a5fcb7d322f7075007c7edd1fd81352870261c9a2e3803c0b54db23215656a4',
                      '5eb4d95836b14a3a867dbcf26039b211ef97b56ed19b962a6a0685a92cabfb13']:
            workers.append({'pid':int(path.name),'source_sha256':digest})
    except (FileNotFoundError,ProcessLookupError):pass
print(json.dumps({'read_only':True,'kernel_launch_requested':False,'completed_main_shards':sorted(main),
                  'complete_auxiliary_files':auxiliary,'verified_publication_count':len(complete),
                  'publication_size_check':'atomic SHA256-checked publications; this snapshot checks sizes',
                  'published_names':complete,'partial_uploads':partials,'matching_upload_receivers':workers}))
